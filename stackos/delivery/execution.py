"""Delivery handoff admission, placement checks, role freezing, and startup orchestration."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import BaseScheduler
from sqlmodel import Session

from stackos.db.models import (
    RunPlanStepStatus,
    TrackerItemStatus,
    TrackerTask,
    TrackerTicketKind,
)
from stackos.delivery._seam import resolve_seam
from stackos.delivery.abort import session_target
from stackos.delivery.capacity import (
    admission_id,
    drain_delivery,
    queue_delivery,
    retain_reservation,
)
from stackos.delivery.receipts import receipt
from stackos.delivery.roles import (
    assignment_error,
    resolve_delivery_settings,
    validate_agent_assignments,
    validate_ticket_execution,
    workflow_agent_assignments,
)
from stackos.delivery.selection import (
    candidate_reconciliation_replay,
    delivery_active,
    excluded_child,
    get_task,
    replacement_error,
    review_replacement_replay,
    workflow_scope,
)
from stackos.delivery.worktree import (
    archive_directory,
    require_delivery_directory,
    retain_directory,
    retain_mcp_config,
)
from stackos.execution_context import ExecutionContext
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.board import task_column
from stackos.repositories.tracker.schema import (
    TaskDeliveryStateOut,
    TrackerTaskOut,
    TrackerTicketOut,
    TrackerTicketSummaryOut,
)
from stackos.repositories.tracker.setup import _delivery_role_defaults
from stackos.repositories.tracker.workflow import workflow_step_ticket_key

if TYPE_CHECKING:
    from stackos.local_runtime.exchange import InvocationExchange
    from stackos.repositories.run_plan_views import RunPlanOut


def validate_start_placement(task: TrackerTask | TrackerTaskOut, *, workflow: bool) -> None:
    """Check canonical placement before a queued snapshot can change projection.

    A running workflow step has its own validated launch scope. Explicit retained-
    handoff recovery may also carry prior invocation history. The caller checks
    that scope and freezes prepared agents without resetting lifecycle or history.
    """
    if task.status not in {TrackerItemStatus.NOT_STARTED, TrackerItemStatus.IN_PROGRESS}:
        raise ValidationError("Task must be open before starting delivery")
    column = task_column(task)
    retained = TaskDeliveryStateOut.from_metadata(task.metadata_json)
    if column == "todo" or (
        column in {"stopped", "in-progress"}
        and (workflow or (retained is not None and retained.status in {"stopped", "complete"}))
    ):
        return
    raise ValidationError(
        "Fresh automatic delivery requires a prepared Todo task. "
        "Place Backlog work in Todo before an explicit handoff; manually active work stays manual.",
        data={"board_column": column, "next_operations": ["tracker.get", "tracker.placeTask"]},
    )


def _normalize_recovery_requests(
    *,
    previous: dict[str, Any],
    project_dir: str | None,
    connection_id: str | None,
    host_key: str | None,
    delivery_agent: dict[str, Any] | None,
    review_agent: dict[str, Any] | None,
    agents: Mapping[str, dict[str, Any]] | None,
    agent_assignments: Mapping[str, str] | None,
    run_plan_id: int | None,
    step_id: str | None,
    controller_run_id: int | None,
    replace_review: dict[str, Any] | None,
    reconcile_candidate: dict[str, Any] | None,
    resolved_settings: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    archive_dir_fn = resolve_seam(archive_directory, "_archive_directory", "archive_directory")
    reconcile_replay_fn = resolve_seam(
        candidate_reconciliation_replay,
        "_candidate_reconciliation_replay",
        "candidate_reconciliation_replay",
    )
    replace_err_fn = resolve_seam(replacement_error, "_replacement_error", "replacement_error")
    replace_replay_fn = resolve_seam(
        review_replacement_replay, "_review_replacement_replay", "review_replacement_replay"
    )
    replaying = False
    if reconcile_candidate is not None:
        from stackos.operations.tracker.schemas import CandidateReconciliation

        archive_dir_fn(
            previous
            if previous.get("connection_id")
            else {"connection_id": connection_id, "project_dir": project_dir}
        )
        if (
            replace_review is not None
            or resolved_settings is not None
            or any(
                value is not None
                for value in (host_key, delivery_agent, review_agent, agents, agent_assignments)
            )
        ):
            raise ValidationError("Candidate reconciliation cannot override execution settings")
        reconcile_candidate = CandidateReconciliation.model_validate(
            reconcile_candidate
        ).model_dump(exclude_none=True)
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise ValidationError(
                "Candidate reconciliation must retain the admitted workflow scope"
            )
        if controller_run_id is not None and previous.get("controller_run_id") != controller_run_id:
            raise ValidationError("Candidate reconciliation controller run changed")
        replaying = reconcile_replay_fn(previous, reconcile_candidate)
    if replace_review is not None:
        from stackos.operations.tracker.schemas import ReviewReplacement

        if resolved_settings is not None or any(
            value is not None
            for value in (
                host_key,
                delivery_agent,
                review_agent,
                agents,
                agent_assignments,
            )
        ):
            raise replace_err_fn(
                "settings_override", "Review replacement cannot override execution settings"
            )
        replace_review = ReviewReplacement.model_validate(replace_review).model_dump(
            exclude_none=True
        )
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise replace_err_fn("scope", "Replacement must retain its admitted workflow scope")
        if controller_run_id is not None and previous.get("controller_run_id") != controller_run_id:
            raise replace_err_fn("scope", "Replacement controller run changed")
        replaying = replace_replay_fn(previous, replace_review)
    return replace_review, reconcile_candidate, replaying


def _resolve_setup_continuation(
    *,
    session: Session,
    project_id: int,
    task: TrackerTaskOut,
    plan: RunPlanOut | None,
    previous: Mapping[str, Any],
    agents: Mapping[str, dict[str, Any]] | None,
    delivery_agent: dict[str, Any] | None,
    review_agent: dict[str, Any] | None,
    host_key: str | None,
    agent_assignments: Mapping[str, str] | None,
    resolved_settings: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None, Mapping[str, str] | None]:
    setup_request_id = (plan.metadata_json or {}).get("project_setup_request_id") if plan else None
    if not setup_request_id:
        return None, resolved_settings, agent_assignments
    from stackos.project_setup_workflow import read_admission

    assert plan is not None
    read_admission(
        session,
        project_id=project_id,
        request_id=setup_request_id,
        run_plan_id=plan.id,
        task_id=task.id,
    )
    if plan.template_key != "core.project-setup":
        raise ValidationError("Setup bootstrap requires the packaged control workflow")
    if previous.get("agents"):
        if any(
            value is not None
            for value in (
                agents,
                delivery_agent,
                review_agent,
                host_key,
                resolved_settings,
            )
        ):
            raise ValidationError("Setup continuation retains its admitted role settings")
        resolved_settings = {
            key: deepcopy(previous[key])
            for key in (
                "project_dir",
                "host_key",
                "agents",
                "mcp_config_ref",
                "mcp_route_identities",
            )
            if key in previous
        }
        resolved_settings["project_id"] = project_id
        agent_assignments = previous.get("agent_assignments", {})
    return setup_request_id, resolved_settings, agent_assignments


def _validate_delivery_target(
    *,
    session: Session,
    target: ExecutionContext | Session,
    scheduler: BaseScheduler,
    project_id: int,
    task: TrackerTaskOut,
    previous: dict[str, Any],
    project_dir: str | None,
    connection_id: str | None,
    local_invocations: InvocationExchange | None,
    mcp_config_ref: dict[str, str] | None,
) -> tuple[Path | None, dict[str, str] | None]:
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    retain_dir_fn = resolve_seam(retain_directory, "_retain_directory", "retain_directory")
    require_dir_fn = resolve_seam(
        require_delivery_directory, "_require_delivery_directory", "require_delivery_directory"
    )
    retain_mcp_fn = resolve_seam(retain_mcp_config, "_retain_mcp_config", "retain_mcp_config")

    if (project_dir is None) == (connection_id is None):
        raise ValidationError("select exactly one local directory or connected computer")
    directory = Path(project_dir).expanduser().resolve() if project_dir else None
    if directory is not None and not directory.is_dir():
        raise ValidationError("project_dir must be an existing working directory")
    if previous.get("uncertain_invocation") or previous.get("needs_attention"):
        raise ConflictError("Invocation outcome needs manual reconciliation before admission")
    if connection_id:
        from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

        row = LocalRuntimeConnectionRepository(target).owned(project_id, connection_id)
        if LocalRuntimeConnectionRepository.public(row)["status"] != "authorized":
            raise ValidationError("Computer authorization unavailable")
        if local_invocations is None:
            raise ValidationError("Connected delivery requires the server invocation exchange")
        scheduler.local_invocations = local_invocations
        local_invocations.require_available(row)
        if previous and previous.get("connection_id") != connection_id:
            raise ValidationError("Task delivery must retain its connected computer")
        if mcp_config_ref is not None:
            raise ValidationError("Connected computer MCP configuration stays local")
    else:
        assert directory is not None
        retain_dir_fn(previous, directory)
        require_dir_fn(session, cast(TrackerTask, task), directory, admission_id_fn(scheduler))
    # Omission on rehandoff preserves the frozen route, including its digest.
    mcp_config_ref = mcp_config_ref or previous.get("mcp_config_ref")
    if mcp_config_ref is not None:
        from stackos.host_mcp.toml_config import mcp_config_identity

        try:
            mcp_config_ref = mcp_config_identity(mcp_config_ref)
        except ValueError as route_error:
            raise ValidationError(str(route_error)) from None
    retain_mcp_fn(previous, mcp_config_ref)
    if previous.get("project_dir"):
        directory = Path(previous["project_dir"])
    return directory, mcp_config_ref


def _resolve_retained_legacy_agents(
    *,
    repo: TrackerRepository,
    project_id: int,
    task: TrackerTaskOut,
    previous: Mapping[str, Any],
    setup_request_id: str | None,
    resolved_settings: dict[str, Any] | None,
    host_key: str | None,
    run_plan_id: int | None,
    agents: Mapping[str, dict[str, Any]] | None,
    delivery_agent: dict[str, Any] | None,
    review_agent: dict[str, Any] | None,
    agent_assignments: Mapping[str, str] | None,
) -> tuple[
    dict[str, Any] | None,
    str | None,
    Mapping[str, dict[str, Any]] | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
    Mapping[str, str] | None,
]:
    role_defaults_fn = resolve_seam(_delivery_role_defaults, "_delivery_role_defaults")
    saved_agents = previous.get("agents") or {
        role: previous[role] for role in ("delivery_agent", "review_agent") if previous.get(role)
    }
    if not (
        previous.get("status") == "stopped"
        and not setup_request_id
        and previous.get("handoff_id")
        and previous.get("job_ref")
        == f"task-delivery:{project_id}:{task.id}:{previous['handoff_id']}"
        and any(
            agent.get("host_key", previous.get("host_key")) == "codex"
            and not agent.get("source_ref")
            for agent in saved_agents.values()
        )
    ):
        return None, host_key, agents, delivery_agent, review_agent, agent_assignments

    # A pre-upgrade task was already admitted. Preserve its whole selection,
    # including untouched tickets; this is not fresh inline Codex admission.
    if (
        resolved_settings is not None
        or (host_key is not None and host_key != previous.get("host_key"))
        or run_plan_id != previous.get("run_plan_id")
    ):
        raise ValidationError("Task delivery must retain its admitted execution scope")
    supplied = list((agents or {}).items())
    for role, override in (("delivery_agent", delivery_agent), ("review_agent", review_agent)):
        if override is not None:
            supplied.append((role, override))
    if any(
        role not in saved_agents
        or any(
            key != "execution_requirements" and saved_agents[role].get(key) != value
            for key, value in override.items()
        )
        for role, override in supplied
    ) or any(
        (previous.get("agent_assignments") or {}).get(key) != role
        for key, role in (agent_assignments or {}).items()
    ):
        raise ValidationError("Task delivery must retain its admitted agent selection")
    retained_agents = deepcopy(saved_agents)
    current_defaults = repo.delivery_defaults(project_id=project_id)
    for role, agent in retained_agents.items():
        current = role_defaults_fn(current_defaults, role)
        for supplied_role, override in supplied:
            if supplied_role == role:
                current = {**current, **override}
        if "execution_requirements" in current:
            # Current obligations do not refresh the admitted native selection.
            agent["execution_requirements"] = current["execution_requirements"]
    return (
        retained_agents,
        previous["host_key"],
        retained_agents,
        None,
        None,
        previous.get("agent_assignments") or {},
    )


def _select_admitted_roles(
    *,
    repo: TrackerRepository,
    project_id: int,
    plan: RunPlanOut | None,
    ordinary: Sequence[TrackerTicketOut | TrackerTicketSummaryOut],
    assignments: Mapping[str, str],
    retained_agents: dict[str, Any] | None,
    agents: Mapping[str, dict[str, Any]] | None,
    review_agent: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], set[str] | None]:
    role_defaults_fn = resolve_seam(_delivery_role_defaults, "_delivery_role_defaults")
    declared = (plan.template_snapshot_json or {}).get("agent_requirements", []) if plan else []
    selected_roles: set[str] | None = None
    defaults = (
        {"agents": retained_agents}
        if retained_agents is not None
        else repo.delivery_defaults(project_id=project_id)
    )
    if declared:
        assert plan is not None
        declared_roles = {requirement["role"] for requirement in declared}
        if agents and set(agents) - declared_roles - {"delivery_agent", "review_agent"}:
            raise ValidationError("Selected agents must bind declared workflow roles")
    if ordinary or declared:
        # Resolve the roles admitted work needs, independent of selection argument form.
        selected_roles = set(assignments.values())
        if ordinary:
            if any(
                (
                    role_defaults_fn(defaults, "review_agent"),
                    review_agent,
                    (agents or {}).get("review_agent"),
                )
            ):
                selected_roles.add("review_agent")
            # Missing reviewer bindings still reject at the independent-review guard below.
            selected_roles.update(
                assignments.get(ticket.key, "delivery_agent") for ticket in ordinary
            )
        if plan:
            available_roles = set(defaults.get("agents") or {}) | set(agents or {})
            for step in plan.steps:
                if step.status in {RunPlanStepStatus.SUCCESS, RunPlanStepStatus.SKIPPED}:
                    continue
                key = workflow_step_ticket_key(plan.id, step.step_id)
                explicit = assignments.get(key) or (step.metadata_json or {}).get(
                    "agent_assignment"
                )
                if explicit:
                    selected_roles.add(explicit)
                elif declared:
                    selected_roles.update(
                        req["role"]
                        for req in declared
                        if (req.get("requirement") == "required" or req["role"] in available_roles)
                        and (
                            not req.get("applies_to_steps")
                            or step.step_id in req["applies_to_steps"]
                        )
                    )
                else:
                    selected_roles.add("delivery_agent")
    return declared, selected_roles


def _resolve_admitted_settings(
    *,
    session: Session,
    project_id: int,
    directory: Path | None,
    previous: Mapping[str, Any],
    host_key: str | None,
    delivery_agent: dict[str, Any] | None,
    review_agent: dict[str, Any] | None,
    agents: Mapping[str, dict[str, Any]] | None,
    selected_roles: set[str] | None,
    mcp_config_ref: dict[str, str] | None,
    retained_agents: dict[str, Any] | None,
    resolved_settings: dict[str, Any] | None,
) -> dict[str, Any]:
    resolve_settings_fn = resolve_seam(resolve_delivery_settings, "resolve_delivery_settings")
    if resolved_settings is None:
        settings = resolve_settings_fn(
            session,
            project_id=project_id,
            project_dir=str(directory) if directory is not None else None,
            host_key=host_key,
            delivery_agent=delivery_agent,
            review_agent=review_agent,
            agents=agents,
            role_keys=selected_roles,
            mcp_config_ref=mcp_config_ref,
            _retained_agents=retained_agents,
            _defer_requirements_to_tickets=True,
            _verify_native_routes=bool(
                not previous.get("project_dir") or previous.get("mcp_route_identities")
            ),
        )
    else:
        if resolved_settings.get("project_id") != project_id or resolved_settings.get(
            "project_dir"
        ) != (str(directory) if directory is not None else None):
            raise ValidationError("Preflight settings must match the handoff project and directory")
        settings = deepcopy(resolved_settings)
        if selected_roles is not None:
            if selected_roles - settings["agents"].keys():
                raise ValidationError("Preflight settings have no selected workflow role binding")
            settings["agents"] = {
                role: agent for role, agent in settings["agents"].items() if role in selected_roles
            }
    route_identities = settings.get("mcp_route_identities", {})
    if (
        previous.get("mcp_route_identities")
        and previous["mcp_route_identities"] != route_identities
    ):
        raise ValidationError("Task delivery must retain its frozen native MCP routes")
    return settings


def _resolve_and_validate_assignments(
    *,
    plan: RunPlanOut | None,
    declared: list[dict[str, Any]],
    tickets: Sequence[TrackerTicketOut | TrackerTicketSummaryOut],
    ordinary: Sequence[TrackerTicketOut | TrackerTicketSummaryOut],
    mirror_keys: set[str],
    excluded_keys: set[str],
    resolved: dict[str, dict[str, Any]],
    assignments: dict[str, str],
) -> None:
    assign_err_fn = resolve_seam(assignment_error, "_assignment_error", "assignment_error")
    workflow_assign_fn = resolve_seam(workflow_agent_assignments, "workflow_agent_assignments")
    validate_assign_fn = resolve_seam(
        validate_agent_assignments, "_validate_agent_assignments", "validate_agent_assignments"
    )
    validate_ticket_fn = resolve_seam(
        validate_ticket_execution, "_validate_ticket_execution", "validate_ticket_execution"
    )

    if ordinary:
        if "review_agent" not in resolved:
            raise ValidationError("Ordinary tickets require an independent review_agent binding")
        # Workflow aliases of the reviewer are not ordinary implementation workers.
        # Compare only the native identities that will actually deliver these tickets.
        for role in {assignments.get(ticket.key, "delivery_agent") for ticket in ordinary}:
            if role not in resolved:
                raise assign_err_fn(None, role, "missing_role_binding")
            agent = resolved[role]
            if role != "review_agent" and (agent["host_key"], agent["name"]) == (
                resolved["review_agent"]["host_key"],
                resolved["review_agent"]["name"],
            ):
                raise ValidationError("Ordinary delivery and review identities must be independent")
    if plan:
        declared_roles = {requirement["role"] for requirement in declared}
        if declared_roles and set(resolved) - declared_roles - {"delivery_agent", "review_agent"}:
            raise ValidationError("Selected agents must bind declared workflow roles")
        pending_steps = {
            step.step_id: (step.metadata_json or {}).get("agent_assignment")
            for step in plan.steps
            if step.status not in {RunPlanStepStatus.SUCCESS, RunPlanStepStatus.SKIPPED}
        }
        selected_steps = workflow_assign_fn(
            requirements=declared,
            steps=pending_steps,
            selected_roles=set(resolved),
            assignments={
                step: assignments[key]
                for step in pending_steps
                if (key := workflow_step_ticket_key(plan.id, step)) in assignments
            },
        )
        assignments.update(
            (workflow_step_ticket_key(plan.id, step), role) for step, role in selected_steps.items()
        )
    for ticket in ordinary:
        assignments.setdefault(ticket.key, "delivery_agent")
        if assignments[ticket.key] == "review_agent":
            raise ValidationError("An ordinary ticket cannot be delivered by its reviewer")
    keys = {ticket.key for ticket in tickets}
    validate_assign_fn(resolved, assignments, keys)
    for ticket in tickets:
        if ticket.status == TrackerItemStatus.COMPLETE or ticket.key in excluded_keys:
            continue
        ticket_role_key = assignments.get(ticket.key)
        if ticket_role_key is not None:
            assert isinstance(ticket, TrackerTicketOut)
            validate_ticket_fn(
                resolved,
                ticket_role_key,
                (ticket.completion_evidence_json or {}).get("automatic_delivery", {}),
                workflow=ticket.key in mirror_keys,
            )


def start_delivery(
    *,
    session: Session | ExecutionContext,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    project_id: int,
    task_key: str,
    project_dir: str | None = None,
    connection_id: str | None = None,
    base_commit_sha: str | None = None,
    local_invocations: InvocationExchange | None = None,
    host_key: str | None = None,
    delivery_agent: dict[str, Any] | None = None,
    review_agent: dict[str, Any] | None = None,
    run_plan_id: int | None = None,
    step_id: str | None = None,
    agent_assignments: Mapping[str, str] | None = None,
    controller_run_id: int | None = None,
    mcp_config_ref: dict[str, str] | None = None,
    agents: Mapping[str, dict[str, Any]] | None = None,
    replace_review: dict[str, Any] | None = None,
    reconcile_candidate: dict[str, Any] | None = None,
    _resolved_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze handoff settings; schedules may retain their internal preflight snapshot.

    _resolved_settings is daemon-internal and absent from operation input schemas.
    It carries source settings already validated for this project and directory.
    """
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    scope_fn = resolve_seam(workflow_scope, "_workflow_scope", "workflow_scope")
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    queue_fn = resolve_seam(queue_delivery, "_queue_delivery", "queue_delivery")
    drain_fn = resolve_seam(drain_delivery, "drain_delivery")
    receipt_fn = resolve_seam(receipt, "_receipt", "receipt")
    retain_res_fn = resolve_seam(retain_reservation, "_retain_reservation", "retain_reservation")
    placement_fn = resolve_seam(
        validate_start_placement, "_validate_start_placement", "validate_start_placement"
    )
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    excluded_fn = resolve_seam(excluded_child, "_excluded_child", "excluded_child")

    session, target = session_target(session)
    repo = TrackerRepository(target)
    task = task_fn(repo, project_id, task_key)
    previous = (task.metadata_json or {}).get("delivery", {})
    replace_review, reconcile_candidate, replaying = _normalize_recovery_requests(
        previous=previous,
        project_dir=project_dir,
        connection_id=connection_id,
        host_key=host_key,
        delivery_agent=delivery_agent,
        review_agent=review_agent,
        agents=agents,
        agent_assignments=agent_assignments,
        run_plan_id=run_plan_id,
        step_id=step_id,
        controller_run_id=controller_run_id,
        replace_review=replace_review,
        reconcile_candidate=reconcile_candidate,
        resolved_settings=_resolved_settings,
    )
    if not replaying:
        scope_fn(repo, project_id, task, run_plan_id, step_id)
    plan = (
        RunPlanRepository(target).get(run_plan_id, project_id=project_id) if run_plan_id else None
    )
    setup_request_id, _resolved_settings, agent_assignments = _resolve_setup_continuation(
        session=session,
        project_id=project_id,
        task=task,
        plan=plan,
        previous=previous,
        agents=agents,
        delivery_agent=delivery_agent,
        review_agent=review_agent,
        host_key=host_key,
        agent_assignments=agent_assignments,
        resolved_settings=_resolved_settings,
    )
    if plan and controller_run_id is not None and controller_run_id != plan.run_id:
        raise ValidationError("Delivery controller run does not match the workflow plan")
    if plan and not replaying:
        RunPlanRepository(target).validate_delivery_controller(
            run_plan_id=plan.id, project_id=project_id, run_id=plan.run_id
        )
    previous = (task.metadata_json or {}).get("delivery", {})
    directory, mcp_config_ref = _validate_delivery_target(
        session=session,
        target=target,
        scheduler=scheduler,
        project_id=project_id,
        task=task,
        previous=previous,
        project_dir=project_dir,
        connection_id=connection_id,
        local_invocations=local_invocations,
        mcp_config_ref=mcp_config_ref,
    )
    if replace_review is not None or reconcile_candidate is not None:
        with lock:
            state, queued = queue_fn(
                session,
                repo,
                project_id,
                task_key,
                status="queued",
                admission_id=admission_id_fn(scheduler),
                slot_reserved=False,
                project_dir=str(directory),
                mcp_config_ref=mcp_config_ref,
                run_plan_id=run_plan_id,
                step_id=step_id,
                replace_review=replace_review,
                reconcile_candidate=reconcile_candidate,
            )
        if queued:
            drain_fn(session_factory=session_factory, scheduler=scheduler)
        return receipt_fn(task_key, state)
    if previous.get("status") in {"queued", "running"}:
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise ValidationError("Task already has automatic delivery for a different scope")
        return receipt_fn(task_key, previous)
    retain_res_fn(previous, admission_id_fn(scheduler))
    scope_fn(repo, project_id, task, run_plan_id, step_id, starting=True)
    placement_fn(task, workflow=run_plan_id is not None)
    snapshot = repo.get(project_id=project_id, task_key=task_key, include_graph=False)
    tickets_by_key = {ticket.key: ticket for ticket in snapshot.tickets}
    excluded_keys = {
        ticket.key for ticket in snapshot.tickets if excluded_fn(ticket, tickets_by_key)
    }
    (
        retained_agents,
        host_key,
        agents,
        delivery_agent,
        review_agent,
        agent_assignments,
    ) = _resolve_retained_legacy_agents(
        repo=repo,
        project_id=project_id,
        task=task,
        previous=previous,
        setup_request_id=setup_request_id,
        resolved_settings=_resolved_settings,
        host_key=host_key,
        run_plan_id=run_plan_id,
        agents=agents,
        delivery_agent=delivery_agent,
        review_agent=review_agent,
        agent_assignments=agent_assignments,
    )
    mirror_keys = (
        {workflow_step_ticket_key(plan.id, step.step_id) for step in plan.steps} if plan else set()
    )
    ordinary = [
        ticket
        for ticket in snapshot.tickets
        if ticket.key not in mirror_keys
        and ticket.key not in excluded_keys
        and ticket.kind == TrackerTicketKind.TICKET
        and ticket.status != TrackerItemStatus.COMPLETE
    ]
    assignments = dict(agent_assignments or {})
    declared, selected_roles = _select_admitted_roles(
        repo=repo,
        project_id=project_id,
        plan=plan,
        ordinary=ordinary,
        assignments=assignments,
        retained_agents=retained_agents,
        agents=agents,
        review_agent=review_agent,
    )
    settings = _resolve_admitted_settings(
        session=session,
        project_id=project_id,
        directory=directory,
        previous=previous,
        host_key=host_key,
        delivery_agent=delivery_agent,
        review_agent=review_agent,
        agents=agents,
        selected_roles=selected_roles,
        mcp_config_ref=mcp_config_ref,
        retained_agents=retained_agents,
        resolved_settings=_resolved_settings,
    )
    host_key = settings["host_key"]
    mcp_config_ref = settings.get("mcp_config_ref")
    resolved = settings["agents"]
    route_identities = settings.get("mcp_route_identities", {})
    _resolve_and_validate_assignments(
        plan=plan,
        declared=declared,
        tickets=snapshot.tickets,
        ordinary=ordinary,
        mirror_keys=mirror_keys,
        excluded_keys=excluded_keys,
        resolved=resolved,
        assignments=assignments,
    )
    state, queued = queue_fn(
        session,
        repo,
        project_id,
        task_key,
        status="queued",
        admission_id=admission_id_fn(scheduler),
        slot_reserved=False,
        ticket_key=None,
        reason=None,
        project_dir=str(directory) if directory is not None else None,
        **(
            {"connection_id": connection_id, "base_commit_sha": base_commit_sha}
            if connection_id
            else {}
        ),
        **({"mcp_config_ref": mcp_config_ref} if mcp_config_ref is not None else {}),
        **({"mcp_route_identities": route_identities} if route_identities else {}),
        host_key=host_key,
        agents=resolved,
        **{
            role: agent
            for role, agent in resolved.items()
            if role in {"delivery_agent", "review_agent"}
        },
        run_plan_id=run_plan_id,
        step_id=step_id,
        agent_assignments=assignments,
        controller_run_id=plan.run_id if plan else None,
    )
    if not queued:
        return receipt_fn(task_key, state)
    with lock:
        session.expire_all()
        if not active_fn(task_fn(repo, project_id, task_key), state["handoff_id"]):
            return receipt_fn(task_key, {**state, "status": "stopped"})
    drain_fn(session_factory=session_factory, scheduler=scheduler)
    with lock:
        session.expire_all()
        task = task_fn(repo, project_id, task_key)
        if not active_fn(task, state["handoff_id"]):
            with suppress(JobLookupError):
                scheduler.remove_job(state["job_ref"], jobstore="memory")
            current = (task.metadata_json or {}).get("delivery", {})
            state = (
                current
                if current.get("handoff_id") == state["handoff_id"]
                else {**state, "status": "stopped"}
            )
    return receipt_fn(task_key, state)


__all__ = [
    "start_delivery",
    "validate_start_placement",
]
