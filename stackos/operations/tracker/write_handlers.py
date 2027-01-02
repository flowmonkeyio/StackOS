"""Write operation handlers for the tracker operation surface."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

from sqlmodel import select
from starlette.concurrency import run_in_threadpool

from stackos import task_delivery
from stackos.artifacts import redact_secret_text
from stackos.db.models import RunPlan, RunPlanStatus
from stackos.mcp.context import MCPContext
from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.tracker.schemas import (
    TrackerConfigureDeliveryInput,
    TrackerControlDeliveryInput,
    TrackerCreateTaskInput,
    TrackerCreateTicketInput,
    TrackerLinkRunPlanInput,
    TrackerPatchInput,
    TrackerPickInput,
    TrackerPlaceTaskInput,
    TrackerRejectTaskInput,
    TrackerReleaseInput,
    TrackerReopenInput,
    TrackerReorderTaskInput,
    TrackerStartDeliveryInput,
    TrackerUpdateTaskContentInput,
    TrackerUpdateTaskInput,
    TrackerUpdateTaskPriorityInput,
    TrackerUpdateTicketInput,
)
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import (
    TrackerMutationOut,
    TrackerReopenOut,
    TrackerRepository,
    TrackerTaskBoardOut,
    TrackerTaskContentOut,
    TrackerTaskOut,
)


async def tracker_configure_delivery(
    inp: TrackerConfigureDeliveryInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[dict[str, Any]]:
    if (
        ctx.extras.get("surface") != "rest"
        or ctx.extras.get("client_surface", "rest") != "rest"
        or ctx.extras.get("trusted_local_admin") is not True
    ):
        raise ValidationError("Delivery defaults require authenticated local-admin setup")
    repo = TrackerRepository(ctx.session)
    if inp.role_patch is not None:
        assert inp.project_dir is not None and inp.expected_revision is not None
        result = repo.patch_delivery_role(
            project_id=inp.project_id,
            project_dir=inp.project_dir,
            expected_revision=inp.expected_revision,
            role=inp.role_patch.role,
            settings=inp.role_patch.settings.model_dump(exclude_unset=True),
            preview=inp.preview,
        )
    elif inp.main_agent is not None:
        result = repo.configure_main_agent(
            project_id=inp.project_id,
            preferences=inp.main_agent.model_dump(exclude_none=True),
        ).model_dump(mode="json")
    elif inp.adopt_sources is not None:
        assert inp.project_dir is not None
        result = repo.adopt_delivery_sources(
            project_id=inp.project_id,
            project_dir=inp.project_dir,
            sources={role: choice.model_dump() for role, choice in inp.adopt_sources.items()},
            preview=inp.preview,
        )
    else:
        assert inp.delivery is not None
        result = repo.configure_delivery(
            project_id=inp.project_id, delivery=inp.delivery.model_dump(exclude_unset=True)
        ).model_dump(mode="json")
    return WriteEnvelope(data=result, run_id=ctx.run_id, project_id=inp.project_id)


def _safe_rejection_reason(reason: str) -> str:
    clean = redact_secret_text(str(reason or "")).strip()
    if not clean:
        raise ValidationError("reason is required to reject a task")
    return clean


async def tracker_control_delivery(
    inp: TrackerControlDeliveryInput, ctx: MCPContext, _emitter: ProgressEmitter, *, action: str
) -> WriteEnvelope[dict[str, Any]]:
    scheduler = ctx.extras.get("scheduler")
    factory = ctx.extras.get("session_factory")
    if scheduler is None or factory is None:
        raise ValidationError("Task delivery requires the running StackOS daemon")
    # Retirement may wait for the scheduler callback. Keep its event loop free.
    result = await run_in_threadpool(
        task_delivery.control_delivery,
        session=ctx.session,
        session_factory=factory,
        scheduler=scheduler,
        project_id=inp.project_id,
        task_key=inp.task_key,
        action=action,
        expected_status=inp.expected_status,
        expected_handoff_id=inp.expected_handoff_id,
        reason=redact_secret_text(inp.reason.strip()),
        controller_run_id=ctx.run_id,
    )
    return WriteEnvelope(data=result, run_id=ctx.run_id, project_id=inp.project_id)


async def tracker_start_delivery(
    inp: TrackerStartDeliveryInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[dict[str, Any]]:
    scheduler = ctx.extras.get("scheduler")
    session_factory = ctx.extras.get("session_factory")
    if scheduler is None or session_factory is None:
        raise ValidationError("Task delivery requires the running StackOS daemon")
    if inp.claim_workflow_step:
        # Authenticated controllers can resume after a process restart without
        # persisting the run token in a CLI receipt or exposing it to an agent.
        if (
            ctx.extras.get("surface") != "rest"
            or ctx.extras.get("auth_scope") != "daemon-admin"
            or inp.run_token is not None
            or not inp.run_plan_id
            or not inp.step_id
            or inp.task_key != f"workflow-{inp.run_plan_id}"
            or inp.replace_review
            or inp.reconcile_candidate
        ):
            raise ValidationError("Workflow claim requires the local operator and matching task")

        plans = RunPlanRepository(ctx.session)
        plans.require_direct_step_control(inp.run_plan_id, project_id=inp.project_id)
        plan = plans.get(inp.run_plan_id, project_id=inp.project_id)
        intake = plan.inputs_json.get("repo_context")
        if (
            plan.template_key != "engineering.tracked-delivery"
            or not isinstance(intake, dict)
            or intake.get("adapter_publishes") is not True
            or plan.status != RunPlanStatus.STARTED
            or not plan.run_id
        ):
            raise ValidationError("Workflow claim requires started unattended tracked delivery")
        task = task_delivery._task(TrackerRepository(ctx.session), inp.project_id, inp.task_key)
        directory = Path(inp.project_dir).expanduser().resolve()
        if not directory.is_dir():
            raise ValidationError("project_dir must be an existing working directory")
        task_delivery._require_delivery_directory(ctx.session, task, directory)
        plans.claim_step(
            run_plan_id=plan.id,
            project_id=inp.project_id,
            run_id=plan.run_id,
            step_id=inp.step_id,
            claimed_by="operator",
        )
    start = partial(
        task_delivery.start_delivery,
        session=ctx.session,
        session_factory=session_factory,
        scheduler=scheduler,
        project_id=inp.project_id,
        task_key=inp.task_key,
        project_dir=inp.project_dir,
        mcp_config_ref=inp.mcp_config_ref.model_dump() if inp.mcp_config_ref else None,
        host_key=inp.host_key,
        delivery_agent=inp.delivery_agent.model_dump(exclude_unset=True)
        if inp.delivery_agent is not None
        else None,
        review_agent=inp.review_agent.model_dump(exclude_unset=True)
        if inp.review_agent is not None
        else None,
        agents={role: choice.model_dump(exclude_unset=True) for role, choice in inp.agents.items()}
        if inp.agents is not None
        else None,
        run_plan_id=inp.run_plan_id,
        step_id=inp.step_id,
        agent_assignments=inp.agent_assignments,
        replace_review=inp.replace_review.model_dump(exclude_unset=True)
        if inp.replace_review
        else None,
        reconcile_candidate=inp.reconcile_candidate.model_dump()
        if inp.reconcile_candidate
        else None,
        controller_run_id=ctx.run_id,
    )
    # Admission can drain queued work synchronously. Keep it off the daemon
    # loop while preserving thread affinity for embedded, inline schedulers.
    result = await run_in_threadpool(start) if hasattr(scheduler, "task_delivery_stop") else start()
    return WriteEnvelope(data=result, run_id=ctx.run_id, project_id=inp.project_id)


def _safe_reopen_reason(reason: str) -> str:
    clean = redact_secret_text(str(reason or "")).strip()
    if not clean:
        raise ValidationError("reason is required to reopen a task or run plan")
    return clean


def _workflow_run_plan_id_from_task_key(task_key: str | None) -> int | None:
    if task_key is None or not task_key.startswith("workflow-"):
        return None
    raw = task_key.removeprefix("workflow-")
    try:
        return int(raw)
    except ValueError:
        return None


def _workflow_run_plan_id_from_run_id(
    ctx: MCPContext,
    *,
    project_id: int,
    run_id: int,
) -> int:
    plan = ctx.session.exec(
        select(RunPlan).where(RunPlan.project_id == project_id, RunPlan.run_id == run_id)
    ).first()
    if plan is None or plan.id is None:
        raise ValidationError(
            "run_id is not linked to a run plan in this project; pass task_key for a manual task",
            data={
                "project_id": project_id,
                "run_id": run_id,
                "next_operations": ["tracker.reopen", "runPlan.list"],
            },
        )
    return int(plan.id)


def _workflow_step_context(
    repo: TrackerRepository,
    inp: TrackerCreateTicketInput,
) -> dict[str, Any] | None:
    if (inp.run_plan_id is None) != (inp.step_id is None):
        raise ValidationError("run_plan_id and step_id must be provided together")
    if inp.run_plan_id is None:
        return None
    step_id = str(inp.step_id or "").strip()
    if not step_id:
        raise ValidationError("step_id is required when run_plan_id is provided")
    context = repo.workflow_step_ticket_context(
        project_id=inp.project_id,
        run_plan_id=inp.run_plan_id,
        step_id=step_id,
        dry_run=inp.dry_run,
    )
    if inp.task_key is not None and inp.task_key != context["task_key"]:
        raise ValidationError(
            "task_key is resolved from run_plan_id and step_id; omit it or pass the workflow task",
            data={"task_key": inp.task_key, "resolved_task_key": context["task_key"]},
        )
    if inp.parent_ticket_key is not None and inp.parent_ticket_key != context["parent_ticket_key"]:
        raise ValidationError(
            "parent_ticket_key is resolved from run_plan_id and step_id; "
            "omit it or pass the workflow step ticket",
            data={
                "parent_ticket_key": inp.parent_ticket_key,
                "resolved_parent_ticket_key": context["parent_ticket_key"],
            },
        )
    return context


def _workflow_source_json(
    source_json: dict[str, Any] | None,
    context: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(source_json or {})
    merged.update(
        {
            key: value
            for key, value in {
                "run_plan_id": context["run_plan_id"],
                "run_plan_key": context["run_plan_key"],
                "run_plan_step_id": context["run_plan_step_id"],
                "step_id": context["step_id"],
                "template_key": context["template_key"],
                "workflow_parent_ticket_key": context["parent_ticket_key"],
            }.items()
            if value is not None
        }
    )
    return merged


def _workflow_ticket_json(raw: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    ticket = dict(raw)
    parent_ticket_key = str(ticket.get("parent_ticket_key") or "").strip()
    if parent_ticket_key and parent_ticket_key != context["parent_ticket_key"]:
        raise ValidationError(
            "parent_ticket_key is resolved from run_plan_id and step_id for each "
            "workflow ticket list item; omit it or pass the workflow step ticket",
            data={
                "ticket_key": ticket.get("key"),
                "parent_ticket_key": parent_ticket_key,
                "resolved_parent_ticket_key": context["parent_ticket_key"],
            },
        )
    ticket["parent_ticket_key"] = context["parent_ticket_key"]
    ticket["run_plan_id"] = context["run_plan_id"]
    ticket["run_plan_step_id"] = context["run_plan_step_id"]
    source_json = ticket.get("source_json") if isinstance(ticket.get("source_json"), dict) else None
    ticket["source_json"] = _workflow_source_json(source_json, context)
    return ticket


async def tracker_create_task(
    inp: TrackerCreateTaskInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).create_task(
        project_id=inp.project_id,
        key=inp.key,
        title=inp.title,
        goal=inp.goal,
        description=inp.description,
        status=inp.status,
        priority_key=inp.priority_key,
        lane_key=inp.lane_key,
        owner=inp.owner,
        task_type=inp.task_type,
        source_kind=inp.source_kind,
        source_json=inp.source_json,
        definition_of_done_json=inp.definition_of_done_json,
        constraints_json=inp.constraints_json,
        expected_outcomes_json=inp.expected_outcomes_json,
        completion_evidence_json=inp.completion_evidence_json,
        context_json=inp.context_json,
        metadata_json=inp.metadata_json,
        created_by=inp.created_by,
        create_default_ticket=inp.create_default_ticket,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_create_ticket(
    inp: TrackerCreateTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    repo = TrackerRepository.for_direct_write(ctx.session, inp.project_id)
    workflow_context = _workflow_step_context(repo, inp)
    task_key = workflow_context["task_key"] if workflow_context else inp.task_key
    tickets_json = inp.tickets_json
    if tickets_json is None and inp.dry_run:
        if inp.key is None or inp.title is None:
            raise ValidationError("key and title are required for a single ticket preview")
        # Validate single tickets through the same read-only path as a one-item list.
        ticket = inp.model_dump(
            exclude_none=True,
            exclude={*MCPInput.model_fields, "project_id", "task_key", "step_id", "dry_run"},
        )
        tickets_json = [ticket]
    if tickets_json is not None:
        if workflow_context is not None:
            tickets_json = [_workflow_ticket_json(item, workflow_context) for item in tickets_json]
        ticket_list_json = {
            "task_key": task_key,
            "tickets": tickets_json,
            "dependencies": inp.dependencies_json or [],
            "created_by": inp.created_by,
        }
        if inp.dry_run:
            out = repo.validate_ticket_list(
                project_id=inp.project_id, ticket_list_json=ticket_list_json
            )
            return WriteEnvelope[TrackerMutationOut](
                data=out,
                run_id=ctx.run_id,
                project_id=inp.project_id,
            )
        env = repo.create_ticket_list(
            project_id=inp.project_id,
            ticket_list_json=ticket_list_json,
            actor=inp.created_by,
        )
        return WriteEnvelope[TrackerMutationOut](
            data=env.data,
            run_id=ctx.run_id,
            project_id=env.project_id,
        )
    parent_ticket_key = (
        workflow_context["parent_ticket_key"] if workflow_context else inp.parent_ticket_key
    )
    source_json = (
        _workflow_source_json(inp.source_json, workflow_context)
        if workflow_context is not None
        else inp.source_json
    )
    if task_key is None or inp.key is None or inp.title is None:
        raise ValidationError("task_key, key, and title are required for single ticket creation")
    env = repo.create_ticket(
        project_id=inp.project_id,
        task_key=task_key,
        key=inp.key,
        title=inp.title,
        goal=inp.goal,
        status=inp.status,
        kind=inp.kind,
        assignee=inp.assignee,
        priority_key=inp.priority_key,
        lane_key=inp.lane_key,
        parent_ticket_key=parent_ticket_key,
        dependency_keys=inp.dependency_keys,
        blocker_reason=inp.blocker_reason,
        outcome=inp.outcome,
        effort=inp.effort,
        source_kind=inp.source_kind,
        source_json=source_json,
        definition_of_done_json=inp.definition_of_done_json,
        constraints_json=inp.constraints_json,
        expected_changes_json=inp.expected_changes_json,
        allowed_paths_json=inp.allowed_paths_json,
        references_json=inp.references_json,
        completion_evidence_json=inp.completion_evidence_json,
        context_json=inp.context_json,
        metadata_json=inp.metadata_json,
        run_plan_id=workflow_context["run_plan_id"] if workflow_context else None,
        run_plan_step_id=workflow_context["run_plan_step_id"] if workflow_context else None,
        created_by=inp.created_by,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_update_task(
    inp: TrackerUpdateTaskInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).update_task(
        project_id=inp.project_id,
        task_key=inp.task_key,
        patch_json=inp.patch_json,
        actor=inp.actor,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_update_task_priority(
    inp: TrackerUpdateTaskPriorityInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerTaskBoardOut]:
    env = TrackerRepository(ctx.session).update_task_board(
        **inp.model_dump(exclude={"run_token", "expected_etag", "response_mode"}),
        actor="local-user:operator"
        if str(ctx.extras.get("auth_scope")).startswith("ui-")
        else None,
    )
    return WriteEnvelope[TrackerTaskBoardOut](data=env.data, project_id=env.project_id)


async def tracker_reorder_task(
    inp: TrackerReorderTaskInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerTaskBoardOut]:
    env = TrackerRepository(ctx.session).update_task_board(
        **inp.model_dump(exclude={"run_token", "expected_etag", "response_mode"}),
        actor="local-user:operator"
        if str(ctx.extras.get("auth_scope")).startswith("ui-")
        else None,
    )
    return WriteEnvelope[TrackerTaskBoardOut](data=env.data, project_id=env.project_id)


async def tracker_place_task(
    inp: TrackerPlaceTaskInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerTaskBoardOut]:
    env = TrackerRepository(ctx.session).update_task_board(
        **inp.model_dump(exclude={"run_token", "expected_etag", "response_mode"}),
        actor="local-user:operator"
        if str(ctx.extras.get("auth_scope")).startswith("ui-")
        else None,
    )
    return WriteEnvelope[TrackerTaskBoardOut](data=env.data, project_id=env.project_id)


async def tracker_update_task_content(
    inp: TrackerUpdateTaskContentInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerTaskContentOut]:
    if ctx.extras.get("surface") != "rest" or ctx.extras.get("trusted_local_admin") is not True:
        raise ValidationError("task content edits require the authenticated local console")
    env = TrackerRepository(ctx.session).update_task_content(
        project_id=inp.project_id,
        task_key=inp.task_key,
        expected_updated_at=inp.expected_updated_at,
        idempotency_key=inp.idempotency_key,
        description=inp.description,
        additional_input=inp.additional_input,
    )
    return WriteEnvelope[TrackerTaskContentOut](data=env.data, project_id=env.project_id)


async def tracker_reject_task(
    inp: TrackerRejectTaskInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    if inp.task_key is None and inp.run_plan_id is None:
        raise ValidationError("task_key or run_plan_id is required")
    if (
        inp.task_key is not None
        and inp.run_plan_id is not None
        and inp.task_key != f"workflow-{inp.run_plan_id}"
    ):
        raise ValidationError(
            "task_key must match workflow-{run_plan_id} when both rejection targets are provided",
            data={"task_key": inp.task_key, "run_plan_id": inp.run_plan_id},
        )
    reason = _safe_rejection_reason(inp.reason)
    workflow_run_plan_id = inp.run_plan_id or _workflow_run_plan_id_from_task_key(inp.task_key)
    if workflow_run_plan_id is not None:
        plan = ctx.session.get(RunPlan, workflow_run_plan_id)
        if plan is not None and plan.project_id == inp.project_id:
            if plan.status in {RunPlanStatus.DRAFT, RunPlanStatus.STARTED, RunPlanStatus.ABORTED}:
                from stackos.task_delivery import abort_run_plan

                abort_run_plan(
                    ctx.session,
                    project_id=inp.project_id,
                    run_plan_id=workflow_run_plan_id,
                    reason=reason,
                    actor=inp.actor,
                    scheduler=ctx.extras.get("scheduler"),
                )
            elif plan.status in {RunPlanStatus.COMPLETED, RunPlanStatus.FAILED}:
                raise ConflictError(
                    "completed or failed workflow run plans cannot be rejected through "
                    "tracker state",
                    data={
                        "task_key": inp.task_key or f"workflow-{workflow_run_plan_id}",
                        "run_plan_id": workflow_run_plan_id,
                        "run_plan_status": plan.status.value,
                        "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
                    },
                )
        else:
            raise ValidationError(
                "workflow task run plan not found in project",
                data={
                    "task_key": inp.task_key or f"workflow-{workflow_run_plan_id}",
                    "run_plan_id": workflow_run_plan_id,
                    "project_id": inp.project_id,
                    "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
                },
            )
        env = TrackerRepository(ctx.session).reject_task(
            project_id=inp.project_id,
            task_key=inp.task_key,
            run_plan_id=workflow_run_plan_id,
            reason=reason,
            actor=inp.actor,
            allow_workflow_reject=True,
        )
    else:
        from stackos.task_delivery import reject_delivery_task

        env = reject_delivery_task(
            ctx.session,
            project_id=inp.project_id,
            task_key=inp.task_key,
            reason=reason,
            actor=inp.actor,
            scheduler=ctx.extras.get("scheduler"),
        )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_reopen(
    inp: TrackerReopenInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerReopenOut]:
    if inp.task_key is None and inp.run_plan_id is None and inp.run_id is None:
        raise ValidationError("task_key, run_plan_id, or run_id is required")
    task_run_plan_id = _workflow_run_plan_id_from_task_key(inp.task_key)
    if inp.task_key is not None and inp.run_id is not None and task_run_plan_id is None:
        raise ValidationError(
            "manual task_key cannot be combined with run_id; pass only task_key to reopen the task",
            data={"task_key": inp.task_key, "run_id": inp.run_id},
        )
    workflow_run_plan_id = inp.run_plan_id or task_run_plan_id
    if inp.run_id is not None:
        run_plan_id_from_run = _workflow_run_plan_id_from_run_id(
            ctx,
            project_id=inp.project_id,
            run_id=inp.run_id,
        )
        if workflow_run_plan_id is not None and workflow_run_plan_id != run_plan_id_from_run:
            raise ValidationError(
                "run_id and run_plan_id/task_key point at different workflows",
                data={
                    "task_key": inp.task_key,
                    "run_plan_id": inp.run_plan_id,
                    "run_id": inp.run_id,
                    "resolved_run_plan_id": run_plan_id_from_run,
                },
            )
        workflow_run_plan_id = run_plan_id_from_run
    if (
        inp.task_key is not None
        and inp.run_plan_id is not None
        and inp.task_key != f"workflow-{inp.run_plan_id}"
    ):
        raise ValidationError(
            "task_key must match workflow-{run_plan_id} when both reopen targets are provided",
            data={"task_key": inp.task_key, "run_plan_id": inp.run_plan_id},
        )
    reason = _safe_reopen_reason(inp.reason)
    if workflow_run_plan_id is not None:
        plans = RunPlanRepository(ctx.session)
        plans.require_direct_step_control(
            workflow_run_plan_id, project_id=inp.project_id, correction=True
        )
        run_env = plans.reopen(
            project_id=inp.project_id,
            run_plan_id=workflow_run_plan_id,
            step_id=inp.step_id,
            reason=reason,
            actor=inp.actor,
        )
        tracker = TrackerRepository(ctx.session)
        snapshot = tracker.get(
            project_id=inp.project_id,
            task_key=f"workflow-{workflow_run_plan_id}",
            include_graph=False,
        )
        task = snapshot.tasks[0] if snapshot.tasks else None
        assert task is None or isinstance(task, TrackerTaskOut)  # This is the default full read.
        out = TrackerReopenOut(
            tracker=snapshot.tracker,
            task=task,
            rev=snapshot.tracker.rev,
            run_plan_id=workflow_run_plan_id,
            run_id=run_env.data.run_id,
            reopened_step_id=run_env.data.reopened_step_id,
            reset_step_ids=run_env.data.reset_step_ids,
            next_operations=run_env.data.next_operations,
        )
        return WriteEnvelope[TrackerReopenOut](
            data=out,
            run_id=run_env.run_id,
            project_id=run_env.project_id,
        )

    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).reopen_task(
        project_id=inp.project_id,
        task_key=str(inp.task_key),
        reason=reason,
        actor=inp.actor,
    )
    return WriteEnvelope[TrackerReopenOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_update_ticket(
    inp: TrackerUpdateTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    if inp.updates_json is not None:
        env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).update_ticket_list(
            project_id=inp.project_id,
            updates_json=inp.updates_json,
            actor=inp.actor,
            dry_run=inp.dry_run,
        )
        return WriteEnvelope[TrackerMutationOut](
            data=env.data,
            run_id=ctx.run_id,
            project_id=env.project_id,
        )
    if inp.ticket_key is None or inp.patch_json is None:
        raise ValidationError("ticket_key and patch_json are required for single ticket update")
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).update_ticket(
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
        patch_json=inp.patch_json,
        actor=inp.actor,
        dry_run=inp.dry_run,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_patch(
    inp: TrackerPatchInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).patch(
        project_id=inp.project_id,
        patch_json=inp.patch_json,
        actor=inp.actor,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_pick(
    inp: TrackerPickInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).pick(
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
        assignee=inp.assignee,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_release(
    inp: TrackerReleaseInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).release(
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
        actor=inp.actor,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


async def tracker_link_run_plan(
    inp: TrackerLinkRunPlanInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[TrackerMutationOut]:
    env = TrackerRepository.for_direct_write(ctx.session, inp.project_id).link_run_plan(
        project_id=inp.project_id,
        task_key=inp.task_key,
        run_plan_id=inp.run_plan_id,
        actor=inp.actor,
    )
    return WriteEnvelope[TrackerMutationOut](
        data=env.data,
        run_id=ctx.run_id,
        project_id=env.project_id,
    )


__all__ = [
    "tracker_control_delivery",
    "tracker_create_task",
    "tracker_create_ticket",
    "tracker_link_run_plan",
    "tracker_patch",
    "tracker_pick",
    "tracker_reject_task",
    "tracker_release",
    "tracker_reopen",
    "tracker_reorder_task",
    "tracker_start_delivery",
    "tracker_update_task",
    "tracker_update_task_content",
    "tracker_update_task_priority",
    "tracker_update_ticket",
]
