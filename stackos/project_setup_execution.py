"""Console admission and setup context for the canonical task-delivery runner."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import BaseScheduler
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as ModelValidationError
from sqlalchemy import func
from sqlalchemy.exc import UnboundExecutionError
from sqlmodel import Session, col, select

from stackos.artifacts import redact_secret_text
from stackos.db.connection import engine_server_environment_id
from stackos.db.json_expressions import json_text
from stackos.db.models import (
    AgentRequest,
    AgentRequestStatus,
    RunPlan,
    TrackerReceiptProjection,
    TrackerTask,
    TrackerTicket,
)
from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    current_execution_context,
    resolve_session_and_context,
)
from stackos.host_mcp import service
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.repositories.base import ConflictError, ValidationError

if TYPE_CHECKING:
    from stackos.repositories.project_setup import SetupAttempt, SetupScope, SetupStartOut
    from stackos.repositories.tracker.schema import TrackerTaskOut, TrackerTicketOut


class MainAgentPreferences(BaseModel):
    """Launch choices only; instructions and specialist contracts have other owners."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    host_key: str | None = Field(default=None, min_length=1)
    model: str | None = Field(default=None, min_length=1)
    model_reasoning_effort: str | None = Field(default=None, min_length=1)
    provider: str | None = Field(default=None, min_length=1)
    profile: str | None = Field(default=None, min_length=1)


INSTRUCTIONS = """You are the project's setup/update coordinator.
Consume the supplied workflowTemplate.authoringGuide project_setup_method and project guidance.
Use only the selected project and requested scope. Preserve compatible local settings.
Work through this existing core.project-setup workflow; do not start a business workflow.
Return the declared setup_report in outputs. Never call projectSetup.report or mutate your own
workflow lifecycle. The daemon validates your unchanged outcome and records setup evidence.
Preparation returns partial with prepared workflow evidence, an adoption_proposal when needed,
and explicit workflow_checks selecting only missing bounded checks by actual configured role.
For infrastructure_only, preparation returns success after the selected preparation is verified;
there is no adoption or native activation phase.
For a question return blocked with setup_report.status needs_input and a managed_ui question.
Consume recorded answers on resume. Preserve completed evidence and partial edits.
Verification returns success only after current readiness is proved. Record executed checks in
setup_activation_checks. Reuse completed_check_references supplied by the owner. Leave only your
own predeclared executed check references for the owner to bind after this invocation retires.
Never invent native consumption, completed references, source identities or local-admin authority.
"""


def resolve_preferences(
    session: Session | ExecutionContext | None,
    project_id: int,
    preferences: Mapping[str, Any] | None = None,
    *,
    inherit_saved: bool = True,
    validate_selection: bool = True,
    fallback_host_key: str | None = None,
) -> dict[str, Any]:
    from stackos.repositories.tracker import TrackerRepository

    raw_session, ctx = resolve_session_and_context(session) if session is not None else (None, None)
    target: ExecutionContext | Session | None = ctx if ctx is not None else raw_session
    defaults = (
        TrackerRepository(target).delivery_defaults(project_id=project_id)
        if target is not None
        else {}
    )
    saved = MainAgentPreferences.model_validate(
        (defaults.get("main_agent") or {}) if inherit_saved else {}
    ).model_dump(exclude_none=True)
    # Omission inherits; explicit null clears a saved selection for this launch.
    explicit = MainAgentPreferences.model_validate(preferences or {}).model_dump(exclude_unset=True)
    saved_host = saved.get("host_key") or defaults.get("host_key") or fallback_host_key
    if explicit.get("host_key") and explicit["host_key"] != saved_host:
        saved = {}
    if "model" in explicit and explicit["model"] != saved.get("model"):
        saved.pop("model_reasoning_effort", None)
    selected = {key: value for key, value in {**saved, **explicit}.items() if value is not None}
    host_key = selected.get("host_key") or defaults.get("host_key") or fallback_host_key
    data_dir = None
    if raw_session is not None:
        runtime_settings = raw_session.info.get("operation_services", {}).get("settings")
        if runtime_settings is not None:
            data_dir = runtime_settings.data_dir
        else:
            # Managed/background sessions have no request services. Settings.db_path
            # binds the daemon's account directory to the database's parent.
            database = raw_session.get_bind().engine.url.database
            if database and database != ":memory:":
                data_dir = Path(database).parent
    if host_key is None:
        # Catalog order is the existing preference order; never substitute an explicit choice.
        host_key = next(
            (
                d.policy.host_key
                for d in service._definitions()
                if d.run_agent
                and d.policy.agent_execution.managed_execution
                and "workspace-write" in d.policy.agent_execution.sandboxes
                and service.inspect_host(d.policy.host_key, data_dir=data_dir).available
            ),
            None,
        )
    if host_key is None:
        raise ValidationError("Install a supported native agent host before starting setup")
    selected["host_key"] = host_key
    # Console preview shares selection/inheritance with launch, while retaining
    # invalid or unavailable saved choices so the operator can repair them.
    if not validate_selection:
        return selected
    host = service.inspect_host(host_key, data_dir=data_dir)
    if host.agent_execution.get("probe_status") == "stale":
        raise ValidationError(
            "Native host or account changed during inspection; refresh before setup"
        )
    error = service.agent_selection_error(
        sandbox="workspace-write", **selected, catalog=host.agent_execution or None
    )
    if error:
        raise ValidationError(error)
    if not host.available or host.agent_execution.get("runnable") in {
        "unavailable",
        "unknown",
        "unsupported",
    }:
        raise ValidationError(f"Selected native host needs setup: {host.message}")
    return selected


def _save(
    session: Session,
    row: AgentRequest,
    attempt: SetupAttempt,
    *,
    _commit: bool = True,
) -> None:
    row.metadata_json = {
        **(row.metadata_json or {}),
        "project_setup": attempt.model_dump(mode="json"),
    }
    row.updated_at = datetime.now(UTC).replace(tzinfo=None)
    session.add(row)
    if _commit:
        session.commit()
    else:
        session.flush()


def _bind_setup_session(
    session: Session,
    stack: ExitStack,
    *,
    project_id: int,
) -> ExecutionContext | Session:
    """Resolve or bind a project-scoped ``ExecutionContext`` for one setup session."""
    raw_session, sess_ctx = resolve_session_and_context(session)
    if sess_ctx is None:
        active_ctx = current_execution_context()
        try:
            bind = raw_session.get_bind()
        except UnboundExecutionError:
            bind = None
        server_env = engine_server_environment_id(bind) or raw_session.info.get(
            "server_environment_id"
        )
        if active_ctx is not None:
            if server_env is None or (
                active_ctx.actor.process_role == "server"
                and active_ctx.actor.environment_id == server_env
            ):
                sess_ctx = replace(
                    active_ctx.without_session(),
                    project_id=project_id,
                    run_id=None,
                ).with_session(raw_session)
        elif server_env is None:
            sess_ctx = ExecutionContext.for_standalone(
                surface="worker",
                project_id=project_id,
            ).with_session(raw_session)
    if sess_ctx is not None:
        stack.enter_context(
            bind_execution_context(
                replace(sess_ctx.without_session(), project_id=project_id, run_id=None)
            )
        )
        return sess_ctx
    return raw_session


def _load(
    session: Session | ExecutionContext,
    project_id: int,
    request_id: int,
) -> tuple[AgentRequest, SetupAttempt]:
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.project_setup import SetupAttempt

    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    row = AgentRequestRepository(target)._fetch(project_id=project_id, request_id=request_id)
    try:
        attempt = SetupAttempt.model_validate((row.metadata_json or {}).get("project_setup"))
    except ModelValidationError as exc:
        raise ConflictError(
            "managed setup request has incompatible metadata; inspect before execution",
            data={
                "project_id": project_id,
                "request_id": request_id,
                "next_action": "inspect_request",
            },
        ) from exc
    if attempt.project_id != project_id or attempt.request_id != request_id or not attempt.managed:
        raise ConflictError("request is not this project's managed setup")
    return row, attempt


def setup_directories(session: Session | ExecutionContext) -> list[str]:
    """Only genuine legacy native ownership remains outside normal task ownership."""
    from stackos.repositories.project_setup import ProjectSetupRepository

    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    return [item.project_dir for item in ProjectSetupRepository(target).managed_admissions()]


def work_projection(
    session: Session | ExecutionContext,
    attempt: SetupAttempt,
) -> Any:
    """Read actual workflow state; domain readiness is a separate retained fact."""
    from stackos.project_setup_workflow import read_admission

    raw_session, _ = resolve_session_and_context(session)
    link = attempt.workflow_admission
    if link is None:
        return None
    read_admission(
        raw_session,
        project_id=attempt.project_id,
        request_id=attempt.request_id,
        run_plan_id=link.run_plan_id,
        task_id=link.task_id,
    )
    plan = raw_session.get(RunPlan, link.run_plan_id)
    task = raw_session.get(TrackerTask, link.task_id)
    assert plan is not None and task is not None
    state = (task.metadata_json or {}).get("delivery", {})
    busy = state.get("status") in {"queued", "running"} or state.get("slot_reserved", False)
    return {
        "run_plan_id": plan.id,
        "run_id": plan.run_id,
        "task_key": task.key,
        "run_status": plan.status.value,
        "delivery_status": state.get("status"),
        "busy": busy,
        "reason": state.get("reason"),
        "can_continue": not busy and plan.status.value != "completed",
        "can_cancel": plan.status.value not in {"completed", "aborted"},
        "can_answer": not busy
        and bool(attempt.question and attempt.question.answer_state == "pending"),
    }


def attempt_projection(
    session: Session | ExecutionContext,
    attempt: SetupAttempt,
) -> tuple[SetupAttempt, Any]:
    """Combine retained domain facts with current work without rewriting either."""
    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    work = work_projection(target, attempt)
    admission = attempt.workflow_admission
    if (
        not work
        or admission is None
        or (work["run_status"] != "aborted" and work["delivery_status"] != "stopped")
    ):
        return attempt, work
    status = attempt.status
    if work["run_status"] == "aborted":
        status = "cancelled"
    elif status in {"queued", "running"}:
        status = "interrupted"
    possible_edits = attempt.partial_changes_possible
    if not possible_edits:
        # This existing index contains only canonical receipt inputs, including
        # retained invocations. Read one scalar for this exact task, never native
        # result bodies or project-wide setup history. A queued launch is no proof
        # that an invocation actually began.
        invocation = json_text(
            col(TrackerReceiptProjection.receipt_json), "execution", "invocation_id"
        )
        latest_invocation = raw_session.exec(
            select(invocation)
            .join(TrackerTicket, col(TrackerReceiptProjection.ticket_id) == col(TrackerTicket.id))
            .where(
                TrackerTicket.project_id == attempt.project_id,
                TrackerTicket.task_id == admission.task_id,
                func.length(invocation) > 0,
            )
            .order_by(
                col(TrackerReceiptProjection.launch_at).desc(),
                col(TrackerReceiptProjection.ticket_id).desc(),
            )
            .limit(1)
        ).first()
        # An accepted report already supplies its effect state; an older
        # invocation must not turn a harmless current question into a warning.
        possible_edits = bool(
            latest_invocation and latest_invocation not in attempt.applied_workflow_results
        )
    return attempt.model_copy(
        update={"status": status, "partial_changes_possible": possible_edits}
    ), work


def _started(
    session: Session | ExecutionContext,
    attempt: SetupAttempt,
    *,
    attached: bool = False,
) -> SetupStartOut:
    from stackos.repositories.project_setup import SetupStartOut

    attempt, work = attempt_projection(session, attempt)
    work = work or {}
    return SetupStartOut(
        attempt=attempt,
        attached=attached,
        run_plan_id=work.get("run_plan_id"),
        run_id=work.get("run_id"),
        task_key=work.get("task_key"),
        next_action="observe_existing_attempt" if attached else "view_work",
    )


def start_managed(
    *,
    project_id: int,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    mode: Literal["setup", "update"],
    workflow_keys: list[str],
    preferences: Mapping[str, Any] | None = None,
    requested_scope: SetupScope = "ready_to_use",
) -> SetupStartOut:
    from stackos.project_setup_workflow import create_admission
    from stackos.repositories.managed_upgrades import ManagedUpgradeRepository
    from stackos.repositories.project_setup import ProjectSetupRepository
    from stackos.repositories.projects import ProjectRepository
    from stackos.repositories.run_plans import RunPlanRepository
    from stackos.task_delivery import resolve_delivery_settings, start_delivery
    from stackos.workflows.run_plan_schema import run_plan_from_template

    with managed_launch_lock, session_factory() as session, ExitStack() as stack:
        target = _bind_setup_session(session, stack, project_id=project_id)
        ManagedUpgradeRepository(target).require_unfenced()
        repo = ProjectSetupRepository(target)
        current = repo._current_attempt(project_id)
        if current and current.workflow_admission:
            work = work_projection(target, current)
            if work is not None and (work["run_status"] in {"draft", "started"} or work["busy"]):
                return _started(target, current, attached=True)
        if (
            current
            and not current.workflow_admission
            and (
                current.status in {"queued", "running", "needs_input"}
                or (current.managed and current.managed.slot_reserved)
            )
        ):
            raise ConflictError("The previous setup owner must retire before tracked setup")
        settings = resolve_preferences(target, project_id, preferences)
        project = ProjectRepository(target).get(project_id)
        if not project.project_dir:
            raise ValidationError("Select or repair the project's bound folder before setup")
        plans = RunPlanRepository(target)
        title = "Set up project workflows" if mode == "setup" else "Update project workflows"
        concrete = None
        if requested_scope == "infrastructure_only":
            loaded = plans._load_template(
                key="core.project-setup",
                project_id=project_id,
                repo_root=None,
                plugin_slug=None,
                source=None,
            )
            concrete = run_plan_from_template(loaded, title=title).model_dump(mode="json")
            concrete["steps"] = [step for step in concrete["steps"] if step["id"] == "prepare"]
            grants = concrete["grant_snapshot_json"]
            grants["mcp_tool_grants"] = [
                grant
                for grant in grants["mcp_tool_grants"]
                if grant.get("step_id") in {None, "prepare"}
            ]
        plan = plans.create(
            project_id=project_id,
            template_key="core.project-setup",
            title=title,
            run_plan_json=concrete,
            _commit=False,
        ).data
        task = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project_id,
                TrackerTask.key == f"workflow-{plan.id}",
            )
        ).one()
        assert task.id is not None
        attempt = create_admission(
            target,
            project_id=project_id,
            run_plan_id=plan.id,
            task_id=task.id,
            mode=mode,
            workflow_keys=workflow_keys,
            preferences=settings,
            requested_scope=requested_scope,
        )
        plan_row = session.get(RunPlan, plan.id)
        assert plan_row is not None
        plan_row.metadata_json = {
            **(plan_row.metadata_json or {}),
            "project_setup_request_id": attempt.request_id,
        }
        session.add(plan_row)
        resolved = resolve_delivery_settings(
            target,
            project_id=project_id,
            project_dir=project.project_dir,
            host_key=settings["host_key"],
            agents={
                "main_agent": {
                    **settings,
                    "name": "project-setup",
                    "instructions": INSTRUCTIONS,
                }
            },
            role_keys={"main_agent"},
            _setup_bootstrap=(attempt.request_id, plan.id, task.id),
        )
        resolved["project_id"] = project_id
        from stackos.task_delivery import _admission_id, _require_delivery_directory

        _require_delivery_directory(
            session, task, Path(project.project_dir), _admission_id(scheduler)
        )
        started = plans.start(plan.id, project_id=project_id).data
        plans.claim_step(
            run_plan_id=plan.id,
            run_id=started.run_id,
            project_id=project_id,
            step_id="prepare",
        )
        start_delivery(
            session=target,
            session_factory=session_factory,
            scheduler=scheduler,
            project_id=project_id,
            task_key=task.key,
            project_dir=project.project_dir,
            run_plan_id=plan.id,
            step_id="prepare",
            controller_run_id=started.run_id,
            agent_assignments={
                f"workflow-{plan.id}-{step.step_id}": "main_agent" for step in plan.steps
            },
            _resolved_settings=resolved,
        )
        return _started(target, attempt)


def assignment_context(
    session: Session | ExecutionContext,
    project_id: int,
    task: TrackerTask | TrackerTaskOut,
    ticket: TrackerTicket | TrackerTicketOut,
    phase: str,
    completed_tickets: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Expose current setup facts, never additional execution authority."""
    from stackos.project_setup_workflow import load_admission
    from stackos.repositories.project_setup import SETUP_GUIDANCE_REF, ProjectSetupRepository
    from stackos.repositories.tracker import TrackerRepository

    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    plan_id = ticket.run_plan_id or (task.source_json or {}).get("run_plan_id")
    if plan_id is None:
        return None
    plan = raw_session.get(RunPlan, plan_id)
    request_id = (plan.metadata_json or {}).get("project_setup_request_id") if plan else None
    if not request_id or plan is None or plan.id is None or task.id is None:
        return None
    _, current = load_admission(
        target,
        project_id=project_id,
        request_id=request_id,
        run_plan_id=plan.id,
        task_id=task.id,
    )
    state = ProjectSetupRepository(target).get(project_id)
    return {
        "request_id": request_id,
        "expected_revision": current.revision,
        "mode": current.mode,
        "requested_scope": current.requested_scope,
        "workflow_keys": current.workflow_keys,
        "guidance_ref": SETUP_GUIDANCE_REF,
        "answers": [answer.model_dump(mode="json") for answer in current.answers],
        "workflow_checks": {
            key: [check.model_dump(mode="json") for check in checks]
            for key, checks in current.workflow_checks.items()
        },
        "workflows": [
            item.model_dump(
                mode="json",
                include={
                    "workflow_key",
                    "status",
                    "revision",
                    "requested_scope",
                    "missing_activation_claims",
                    "result_ref",
                    "detail_ref",
                },
            )
            for item in state.workflows
            if item.workflow_key in current.workflow_keys
        ],
        "setup_detail_ref": state.detail_ref,
        "adoption_readback": TrackerRepository(target).delivery_defaults(project_id=project_id),
        "delivery_defaults_digest": state.delivery_defaults_digest,
        "completed_check_references": _completed_checks(target, current, completed_tickets),
    }


def _completed_checks(
    session: Session | ExecutionContext,
    current: SetupAttempt,
    completed_tickets: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Derive references from accepted child receipts, without another proof store."""
    from stackos.repositories.project_setup import (
        ProjectSetupRepository,
        SetupActivationCheck,
        SetupProofReference,
        VerifiedSetup,
        _digest,
    )

    admission = current.workflow_admission
    if admission is None:
        return []
    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    repo = ProjectSetupRepository(target)
    checks = []
    phases: tuple[Literal["delivery", "review"], ...] = ("delivery", "review")
    for ticket in completed_tickets:
        if ticket.get("parent_ticket_key") != f"workflow-{admission.run_plan_id}-activate-verify":
            continue
        automatic = (ticket.get("completion_evidence_json") or {}).get("automatic_delivery", {})
        for phase in phases:
            receipt = automatic.get(phase, {})
            if receipt.get("validated_outcome") != "success":
                continue
            native = receipt.get("result", {})
            outputs = json.loads(native["outputs"])
            observations = outputs.get("setup_activation_checks", [])
            reference = SetupProofReference(
                kind="task_phase",
                task_id=ticket["task_id"],
                ticket_id=ticket["id"],
                attempt=automatic["attempt"],
                phase=phase,
                invocation_id=receipt["execution"]["invocation_id"],
                outcome_digest=_digest(native),
            )
            outcome = repo._task_phase_outcome(current.project_id, reference, "passed")
            agent = outcome["sessions"][phase]["agent_snapshot"]
            for workflow, requests in current.workflow_checks.items():
                for request in requests:
                    if request.role != receipt.get("selected_role") or not any(
                        isinstance(item, dict)
                        and item.get("status") == "passed"
                        and item.get("environment_ref") == request.environment_ref
                        and item.get("evidence_ref") == request.evidence_ref
                        and isinstance(item.get("claims"), list)
                        and set(request.claims) <= set(item["claims"])
                        for item in observations
                    ):
                        continue
                    stored = repo._row(current.project_id, workflow)
                    if stored is None or not isinstance(stored.latest_result_json, dict):
                        continue
                    proof = VerifiedSetup.model_validate(stored.latest_result_json["verification"])
                    roles = repo.activation_role_claims(current.project_id, proof.sources)
                    check = SetupActivationCheck(
                        claims=request.claims,
                        origin="executed",
                        status="passed",
                        basis=repo.activation_basis(
                            current.project_id, proof, environment_ref=request.environment_ref
                        ),
                        reference=reference,
                        evidence_ref=request.evidence_ref,
                        execution=repo.execution_binding(current.project_id, request.role, agent)
                        if any(claim in roles for claim in request.claims)
                        else None,
                    )
                    checks.append(
                        {"workflow_key": workflow, "check": check.model_dump(mode="json")}
                    )
    return checks


def bind_verification(
    session: Session | ExecutionContext,
    project_id: int,
    task: TrackerTask | TrackerTaskOut,
    attempt: SetupAttempt,
) -> None:
    """Resolve newly adopted settings once, before the pending verifier can launch."""
    from stackos.repositories.tracker import TrackerRepository
    from stackos.repositories.tracker.workflow import workflow_step_ticket_key
    from stackos.task_delivery import (
        _validate_agent_assignments,
        _validate_ticket_execution,
        resolve_delivery_settings,
    )

    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    task_row = raw_session.get(TrackerTask, task.id)
    admission = attempt.workflow_admission
    assert task_row is not None and admission is not None
    state = deepcopy((task_row.metadata_json or {})["delivery"])
    role_keys = {check.role for checks in attempt.workflow_checks.values() for check in checks}
    role = next(iter(role_keys), "main_agent") if len(role_keys) <= 1 else "main_agent"
    key = workflow_step_ticket_key(admission.run_plan_id, "activate-verify")
    repo = TrackerRepository(target)
    verifier = repo.brief(project_id=project_id, ticket_key=key).ticket
    if (verifier.completion_evidence_json or {}).get("automatic_delivery"):
        raise ConflictError("Setup verification already has frozen native evidence")
    selected = role_keys - {"main_agent"}
    if len(role_keys) > 1:
        selected.add("review_agent")
    if selected:
        resolved = resolve_delivery_settings(
            target,
            project_id=project_id,
            project_dir=state["project_dir"],
            role_keys=selected,
            mcp_config_ref=state.get("mcp_config_ref"),
        )
        state["agents"] = {**state["agents"], **resolved["agents"]}
        state["mcp_route_identities"] = {
            **state.get("mcp_route_identities", {}),
            **resolved.get("mcp_route_identities", {}),
        }
    state["agent_assignments"] = {**state.get("agent_assignments", {}), key: role}
    _validate_ticket_execution(state["agents"], role, {}, workflow=True)
    if len(role_keys) > 1:
        # The agent's explicit bounded check requests are the work definition.
        # Ordinary children use the existing independent review and activation edge.
        for index, selected_role in enumerate(sorted(role_keys - {"review_agent"})):
            _validate_ticket_execution(state["agents"], selected_role, {})
            child_key = f"{task_row.key}-check-{selected_role}"
            requests = [
                {"workflow_key": workflow, **check.model_dump(mode="json")}
                for workflow, checks in attempt.workflow_checks.items()
                for check in checks
                if check.role == selected_role or (index == 0 and check.role == "review_agent")
            ]
            child = repo.create_ticket(
                project_id=project_id,
                task_key=task_row.key,
                key=child_key,
                title=f"Verify selected {selected_role} setup checks",
                goal="Execute only the selected bounded readiness checks under the actual role.",
                parent_ticket_key=key,
                dependency_keys=[key],
                run_plan_id=admission.run_plan_id,
                run_plan_step_id=verifier.run_plan_step_id,
                definition_of_done_json=[
                    "Return setup_activation_checks for the assigned role with exact claims, "
                    "status, environment_ref and evidence_ref.",
                    "The distinct reviewer performs only its selected missing checks "
                    "and reviews the delivered proof.",
                ],
                context_json={"setup_checks": requests},
                commit=False,
            ).data.ticket
            assert child is not None
            state["agent_assignments"][child.key] = selected_role
    _validate_agent_assignments(
        state["agents"],
        state["agent_assignments"],
        {
            ticket.key
            for ticket in repo.get(
                project_id=project_id, task_key=task_row.key, include_graph=False
            ).tickets
        },
    )
    task_row.metadata_json = {**(task_row.metadata_json or {}), "delivery": state}
    raw_session.add(task_row)
    raw_session.flush()


def continue_managed(
    project_id: int,
    request_id: int,
    *,
    expected_revision: int,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    question_id: str | None = None,
    question_revision: int | None = None,
    answer: str | None = None,
) -> SetupStartOut:
    from stackos.project_setup_workflow import load_admission
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.managed_upgrades import ManagedUpgradeRepository
    from stackos.repositories.project_setup import SetupAnswer, SetupAttempt
    from stackos.repositories.run_plans import RunPlanRepository
    from stackos.task_delivery import start_delivery

    with managed_launch_lock, session_factory() as session, ExitStack() as stack:
        target = _bind_setup_session(session, stack, project_id=project_id)
        ManagedUpgradeRepository(target).require_unfenced()
        row = AgentRequestRepository(target)._fetch(project_id=project_id, request_id=request_id)
        current = SetupAttempt.model_validate((row.metadata_json or {}).get("project_setup"))
        link = current.workflow_admission
        if link is None:
            raise ConflictError("Historical native setup cannot be resumed by tracked delivery")
        row, current = load_admission(
            target,
            project_id=project_id,
            request_id=request_id,
            run_plan_id=link.run_plan_id,
            task_id=link.task_id,
        )
        work = work_projection(target, current)
        if current.revision != expected_revision or not work or not work["can_continue"]:
            raise ConflictError("Setup work changed or has not retired; refresh before continuing")
        if current.question and current.question.answer_state == "pending":
            if (
                question_id is None
                or question_revision is None
                or (question_id, question_revision)
                != (
                    current.question.question_id,
                    current.question.revision,
                )
                or not answer
                or not answer.strip()
            ):
                raise ConflictError("Answer the current setup question before continuing")
            current.answers.append(
                SetupAnswer(
                    question_id=question_id,
                    question_revision=question_revision,
                    question_request_id=request_id,
                    answer=answer,
                    answered_at=datetime.now(UTC).replace(tzinfo=None),
                )
            )
            current.question.answer_state = "answered"
        elif answer is not None:
            raise ConflictError("There is no pending setup question to answer")
        current.status = "queued"
        current.revision += 1
        _save(session, row, current, _commit=False)
        plans = RunPlanRepository(target)
        plan = plans.get(link.run_plan_id, project_id=project_id)
        step = next((item for item in plan.steps if item.status.value != "success"), None)
        if step is None:
            raise ConflictError("Setup workflow has no remaining work")
        plans.reopen(
            run_plan_id=plan.id,
            project_id=project_id,
            step_id=step.step_id,
            reason="Continue remaining project setup work",
            actor="project-setup",
        )
        plans.claim_step(
            run_plan_id=plan.id,
            run_id=plan.run_id,
            project_id=project_id,
            step_id=step.step_id,
        )
        start_delivery(
            session=target,
            session_factory=session_factory,
            scheduler=scheduler,
            project_id=project_id,
            task_key=work["task_key"],
            project_dir=link.project_dir,
            run_plan_id=plan.id,
            step_id=step.step_id,
            controller_run_id=plan.run_id,
        )
        return _started(target, current, attached=True)


def cancel_setup(
    project_id: int,
    request_id: int,
    *,
    expected_revision: int | None,
    external_work_stopped: bool,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
) -> SetupAttempt:
    from stackos.project_setup_workflow import load_admission, read_admission
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.project_setup import ProjectSetupRepository, SetupAttempt
    from stackos.task_delivery import abort_run_plan

    with session_factory() as session, ExitStack() as stack:
        target = _bind_setup_session(session, stack, project_id=project_id)
        row = AgentRequestRepository(target)._fetch(project_id=project_id, request_id=request_id)
        current = SetupAttempt.model_validate((row.metadata_json or {}).get("project_setup"))
        if current.entry_kind == "existing_agent":
            return ProjectSetupRepository(target).cancel_existing(
                project_id,
                request_id=request_id,
                expected_revision=expected_revision,
                external_work_stopped=external_work_stopped,
            )
        link = current.workflow_admission
        if link:
            row, current = load_admission(
                target,
                project_id=project_id,
                request_id=request_id,
                run_plan_id=link.run_plan_id,
                task_id=link.task_id,
            )
            if expected_revision is not None and current.revision != expected_revision:
                raise ConflictError("Setup changed before cancellation; refresh")
            # The canonical abort releases its lock before waiting for native
            # retirement. Do not retain this adapter's transaction across that wait.
            session.commit()
            abort_run_plan(
                target,
                run_plan_id=link.run_plan_id,
                project_id=project_id,
                reason="Project setup cancelled",
                actor="project-setup",
                scheduler=scheduler,
            )
            with managed_launch_lock:
                row, current = read_admission(
                    target,
                    project_id=project_id,
                    request_id=request_id,
                    run_plan_id=link.run_plan_id,
                    task_id=link.task_id,
                )
                return attempt_projection(target, current)[0]
    return _cancel_legacy(
        project_id, request_id, session_factory=session_factory, scheduler=scheduler
    )


def _cancel_legacy(
    project_id: int,
    request_id: int,
    *,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
) -> SetupAttempt:
    from stackos.task_delivery import _admission_id, _request_delivery_drain

    with managed_launch_lock, session_factory() as session, ExitStack() as stack:
        target = _bind_setup_session(session, stack, project_id=project_id)
        row, attempt = _load(target, project_id, request_id)
        assert attempt.managed is not None
        if (
            attempt.status in {"success", "partial", "failed", "cancelled"}
            and not attempt.managed.slot_reserved
            and service.active_request_execution(project_id, request_id, include_handoff=True)
            is None
        ):
            return attempt
        attempt.managed.cancel_requested = True
        calls = service.cancel_request_invocations(project_id, request_id)
        native = (row.metadata_json or {}).get("native_execution")
        # Queued callbacks are fenced before admission. Running/restarted invocations
        # retain their slot until their owning callback observes actual retirement.
        if (not attempt.managed.callback_started and not native) or (
            native and native.get("finished_at") and not native.get("stop_error") and not calls
        ):
            attempt.status = "cancelled"
            attempt.managed.slot_reserved = False
            row.status = AgentRequestStatus.FAILED
            row.claim_token_hash = None
            row.completed_at = datetime.now(UTC).replace(tzinfo=None)
            getattr(scheduler, "project_setup_claims", {}).pop(request_id, None)
        else:
            attempt.managed.diagnostic = (
                "Cancellation requested; waiting for native retirement"
                if attempt.managed.admission_id == _admission_id(scheduler)
                else "Earlier daemon invocation needs native retirement reconciliation"
            )
        _save(session, row, attempt)
    for call in calls:
        service.retire_invocation(call)
    # Scheduler availability must not prevent native cancellation. Keep scheduler
    # I/O outside the launch lock; persisted cancellation already fences callbacks.
    try:
        scheduler.remove_job(attempt.managed.job_ref, jobstore="memory")
    except JobLookupError:
        pass
    except Exception as exc:
        with managed_launch_lock, session_factory() as session, ExitStack() as stack:
            target = _bind_setup_session(session, stack, project_id=project_id)
            row, current = _load(target, project_id, request_id)
            assert current.managed is not None
            current.managed.diagnostic = (
                "Cancellation fenced the invocation; queue removal needs repair: "
                + redact_secret_text(str(exc))[:1500]
            )
            _save(session, row, current)
    _request_delivery_drain(session_factory, scheduler)
    with session_factory() as session, ExitStack() as stack:
        target = _bind_setup_session(session, stack, project_id=project_id)
        return _load(target, project_id, request_id)[1]
