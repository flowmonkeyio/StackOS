"""Repository for StackOS run plans and approval gates."""

from __future__ import annotations

import builtins
import secrets
import sys
from datetime import UTC, datetime
from typing import Any

from sqlmodel import Session, col, select

from stackos.db.models import (
    APPROVAL_REQUEST_STATUS_TRANSITIONS,
    RUN_PLAN_STATUS_TRANSITIONS,
    RUN_PLAN_STEP_STATUS_TRANSITIONS,
    ActionCall,
    ActionCallStatus,
    ApprovalRequest,
    ApprovalRequestStatus,
    ContextSnapshot,
    Run,
    RunKind,
    RunPlan,
    RunPlanStatus,
    RunPlanStep,
    RunPlanStepStatus,
    RunStatus,
    TrackerTask,
)
from stackos.repositories.base import (
    ConflictError,
    Envelope,
    NotFoundError,
    Page,
    ValidationError,
    cursor_paginate_desc,
    validate_transition,
)
from stackos.repositories.run_plan_contracts import (
    RunPlanWorkflowContractOut,
    inspect_workflow_contract,
)
from stackos.repositories.run_plan_dependencies import (
    completed_dependency_step_ids,
    incomplete_step_dependencies,
    transitive_step_dependencies,
)
from stackos.repositories.run_plan_lifecycle import (
    RunPlanConsistencyIssueOut,
    RunPlanConsistencyOut,
    RunPlanLifecycleReconciler,
)
from stackos.repositories.run_plan_output_contracts import validate_step_expected_outputs
from stackos.repositories.run_plan_state import TERMINAL_STEP_STATUSES
from stackos.repositories.run_plan_views import (
    ApprovalRequestOut,
    RunPlanOut,
    RunPlanReopenOut,
    RunPlanStartOut,
    RunPlanStepHandoffOut,
    RunPlanStepOut,
    RunPlanSummaryOut,
    bounded_step_payload,
    direct_dependency_handoffs,
    jsonable,
    step_action_execution_guidance,
)
from stackos.repositories.runs import RunOut, RunRepository
from stackos.workflows.run_plan_grants import allowed_tools_for_run_plan_step
from stackos.workflows.run_plan_schema import (
    RunPlanIssue,
    RunPlanValidationOut,
    find_run_plan_secret_findings,
    parse_run_plan_obj,
    run_plan_from_template,
    run_plan_readiness_warnings,
    validate_run_plan_obj,
)
from stackos.workflows.template_loader import (
    IncompatibleWorkflowExtension,
    LoadedWorkflowTemplate,
    WorkflowTemplateLoader,
)


def __getattr__(name: str) -> Any:
    if name == "TrackerRepository":
        from stackos.repositories.tracker import TrackerRepository

        globals()[name] = TrackerRepository
        return TrackerRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


RUN_PLAN_CONTROLLER_SKILL = "stackos/run-plan-controller"


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


def _token() -> str:
    return secrets.token_urlsafe(32)


def _required_id(value: int | None) -> int:
    if value is None:
        raise RuntimeError("expected persisted row id")
    return int(value)


def _jsonable(value: Any) -> Any:
    return jsonable(value)


class RunPlanSecretValidationError(ValidationError):
    """Shared scanner rejection with bounded, value-free structural findings."""


def _ensure_no_secrets(value: Any, *, label: str, workflow_metadata: bool = False) -> None:
    scan = find_run_plan_secret_findings(value, workflow_metadata=workflow_metadata)
    if scan.findings:
        raise RunPlanSecretValidationError(
            f"{label} must not contain secrets as raw values; use credential_ref for provider "
            "auth or secret.set with an exact $secret_ref marker for action payload values",
            data={"rule": "raw_secret", "paths": scan.paths, **scan.model_dump()},
        )


class RunPlanRepository:
    """Concrete run-plan storage and lifecycle.

    This repository owns StackOS run-plan rows. It links to ``runs`` when a
    plan starts so execution has a generic audit row.
    """

    def __init__(self, session: Session) -> None:
        self._s = session

    def validate_plan(
        self,
        *,
        run_plan_json: dict[str, Any] | None = None,
        template_key: str | None = None,
        project_id: int | None = None,
        repo_root: str | None = None,
        plugin_slug: str | None = None,
        source: str | None = None,
        inputs_json: dict[str, Any] | None = None,
        selected_context_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
        enforce_required_inputs: bool = False,
    ) -> RunPlanValidationOut:
        explicit = None
        if run_plan_json is not None:
            explicit = validate_run_plan_obj(run_plan_json)
            if project_id is None or explicit.plan is None:
                return explicit
            # Creation loads a referenced template even for a caller-supplied plan.
            template_key = template_key or explicit.plan.template_key
            if template_key is None:
                return explicit
        if template_key is None:
            return RunPlanValidationOut(
                valid=False,
                errors=[
                    RunPlanIssue(
                        path="$",
                        message="run_plan_json or template_key is required",
                        code="missing_plan",
                    )
                ],
            )
        try:
            loaded = self._load_template(
                key=template_key,
                project_id=project_id,
                repo_root=repo_root,
                plugin_slug=plugin_slug,
                source=source,
            )
            if explicit is not None:
                loaded.require_compatible_steps()
                return explicit
            plan = run_plan_from_template(
                loaded,
                inputs_json=inputs_json,
                selected_context_json=selected_context_json,
                metadata_json=metadata_json,
                enforce_required_inputs=enforce_required_inputs,
            )
        except IncompatibleWorkflowExtension as exc:
            return RunPlanValidationOut(
                valid=False,
                errors=[RunPlanIssue(**issue.model_dump()) for issue in exc.issues],
            )
        except Exception as exc:
            return RunPlanValidationOut(
                valid=False,
                errors=[RunPlanIssue(path="$", message=str(exc), code="template_error")],
            )
        return RunPlanValidationOut(
            valid=True,
            plan=plan,
            warnings=run_plan_readiness_warnings(plan),
        )

    def create(
        self,
        *,
        project_id: int,
        run_plan_json: dict[str, Any] | None = None,
        template_key: str | None = None,
        repo_root: str | None = None,
        plugin_slug: str | None = None,
        source: str | None = None,
        key: str | None = None,
        title: str | None = None,
        inputs_json: dict[str, Any] | None = None,
        context_snapshot_id: int | None = None,
        selected_context_json: dict[str, Any] | None = None,
        created_by: str | None = None,
        metadata_json: dict[str, Any] | None = None,
        _commit: bool = True,
    ) -> Envelope[RunPlanOut]:
        self._require_project(project_id, reserve=False)
        loaded: LoadedWorkflowTemplate | None = None
        if template_key is not None:
            loaded = self._load_template(
                key=template_key,
                project_id=project_id,
                repo_root=repo_root,
                plugin_slug=plugin_slug,
                source=source,
            )

        if run_plan_json is not None:
            plan = parse_run_plan_obj(run_plan_json)
            if loaded is None and plan.template_key is not None:
                loaded = self._load_template(
                    key=plan.template_key,
                    project_id=project_id,
                    repo_root=repo_root,
                    plugin_slug=plugin_slug,
                    source=source,
                )
            if loaded is not None:
                loaded.require_compatible_steps()
        elif loaded is not None:
            try:
                plan = run_plan_from_template(
                    loaded,
                    key=key,
                    title=title,
                    inputs_json=inputs_json,
                    context_snapshot_id=context_snapshot_id,
                    selected_context_json=selected_context_json,
                    metadata_json=metadata_json,
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
        else:
            raise ValidationError("run_plan_json or template_key is required")

        snapshot_id = (
            context_snapshot_id if context_snapshot_id is not None else plan.context_snapshot_id
        )
        if snapshot_id is not None:
            self._require_context_snapshot(project_id, snapshot_id)

        # Cold template/catalog loading can commit this Session. Revalidate
        # after setup and reserve through the plan, steps and tracker writes.
        self._require_project(project_id)
        now = _utcnow()
        row = RunPlan(
            project_id=project_id,
            template_id=loaded.summary.template_id if loaded is not None else None,
            template_version_id=loaded.summary.version_id if loaded is not None else None,
            context_snapshot_id=snapshot_id,
            key=plan.key,
            title=plan.title,
            goal=plan.goal,
            status=RunPlanStatus.DRAFT,
            template_key=loaded.summary.key if loaded is not None else plan.template_key,
            template_version=(
                loaded.summary.version if loaded is not None else plan.template_version
            ),
            template_source=loaded.summary.source if loaded is not None else plan.template_source,
            template_origin_path=loaded.summary.origin_path if loaded is not None else None,
            template_snapshot_json=(
                _jsonable(loaded.spec.model_dump(mode="json")) if loaded is not None else None
            ),
            inputs_json=_jsonable(plan.inputs_json),
            selected_context_json=(
                _jsonable(plan.selected_context_json)
                if plan.selected_context_json is not None
                else None
            ),
            context_filters_json=(
                _jsonable(plan.context_filters_json)
                if plan.context_filters_json is not None
                else None
            ),
            grant_snapshot_json=(
                _jsonable(plan.grant_snapshot_json)
                if plan.grant_snapshot_json is not None
                else None
            ),
            budget_snapshot_json=(
                _jsonable(plan.budget_snapshot_json)
                if plan.budget_snapshot_json is not None
                else None
            ),
            policy_snapshot_json=(
                _jsonable(plan.policy_snapshot_json)
                if plan.policy_snapshot_json is not None
                else None
            ),
            output_contract_json=(
                _jsonable(plan.output_contract_json)
                if plan.output_contract_json is not None
                else None
            ),
            metadata_json=_jsonable(plan.metadata_json) if plan.metadata_json is not None else None,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self._s.add(row)
        self._s.flush()
        assert row.id is not None

        step_rows: dict[str, RunPlanStep] = {}
        for index, step in enumerate(plan.steps):
            step_row = RunPlanStep(
                run_plan_id=row.id,
                step_id=step.id,
                title=step.title,
                purpose=step.purpose,
                position=step.position if step.position is not None else index,
                status=RunPlanStepStatus.PENDING,
                depends_on_json=_jsonable(step.depends_on),
                input_refs_json=_jsonable(step.input_refs),
                context_refs_json=_jsonable(step.context_refs),
                action_refs_json=_jsonable(step.action_refs),
                resource_refs_json=_jsonable(step.resource_refs),
                policy_refs_json=_jsonable(step.policy_refs),
                approval_refs_json=_jsonable(step.approval_refs),
                output_refs_json=_jsonable(step.output_refs),
                instructions_json=_jsonable(step.instructions),
                success_criteria_json=_jsonable(step.success_criteria),
                action_payloads_json=(
                    _jsonable(step.action_payloads_json)
                    if step.action_payloads_json is not None
                    else None
                ),
                expected_outputs_json=(
                    _jsonable(step.expected_outputs_json)
                    if step.expected_outputs_json is not None
                    else None
                ),
                metadata_json=(
                    _jsonable(step.metadata_json) if step.metadata_json is not None else None
                ),
                created_at=now,
                updated_at=now,
            )
            self._s.add(step_row)
            self._s.flush()
            step_rows[step.id] = step_row

        for approval in plan.approvals:
            approval_row = ApprovalRequest(
                project_id=project_id,
                run_plan_id=row.id,
                run_plan_step_id=(
                    step_rows[approval.step_id].id if approval.step_id is not None else None
                ),
                approval_key=approval.key,
                title=approval.title or approval.key,
                description=approval.description,
                required_when=approval.required_when,
                approver=approval.approver,
                status=ApprovalRequestStatus.PENDING,
                requested_by=created_by,
                metadata_json=(
                    _jsonable(approval.metadata_json)
                    if approval.metadata_json is not None
                    else None
                ),
                created_at=now,
                updated_at=now,
            )
            self._s.add(approval_row)

        _sym("TrackerRepository")(self._s).mirror_run_plan_created(
            plan=row,
            steps=list(step_rows.values()),
            created_by=created_by,
        )

        if _commit:
            self._s.commit()
            self._s.refresh(row)
        else:
            self._s.flush()
        return Envelope(data=self._plan_out(row), project_id=project_id)

    def start(self, run_plan_id: int, *, project_id: int) -> Envelope[RunPlanStartOut]:
        row = self._fetch_plan(run_plan_id)
        if row.project_id != project_id:
            raise NotFoundError(
                f"run plan {run_plan_id} not found in project {project_id}",
                data={"project_id": project_id, "run_plan_id": run_plan_id},
            )
        if row.status != RunPlanStatus.DRAFT:
            raise ConflictError(
                "run plan has already been started or closed",
                data={
                    "run_plan_id": run_plan_id,
                    "status": row.status.value,
                    "run_id": row.run_id,
                },
            )

        token = _token()
        env = RunRepository(self._s).start(
            project_id=row.project_id,
            kind=RunKind.RUN_PLAN,
            client_session_id=token,
            metadata_json={
                "stackos_type": "run-plan",
                "run_plan_id": row.id,
                "skill_name": RUN_PLAN_CONTROLLER_SKILL,
                "template_key": row.template_key,
            },
            _commit=False,
        )
        run = env.data
        validate_transition(
            row.status,
            RunPlanStatus.STARTED,
            RUN_PLAN_STATUS_TRANSITIONS,
            label="run_plan.status",
        )
        row.status = RunPlanStatus.STARTED
        row.run_id = run.id
        row.started_at = _utcnow()
        row.updated_at = row.started_at
        if row.metadata_json is None:
            row.metadata_json = {}
        row.metadata_json = {**row.metadata_json, "run_id": run.id}
        if row.context_snapshot_id is not None:
            snapshot = self._s.get(ContextSnapshot, row.context_snapshot_id)
            if snapshot is not None and snapshot.run_id is None:
                snapshot.run_id = run.id
                self._s.add(snapshot)
        self._s.add(row)
        _sym("TrackerRepository")(self._s).mirror_run_plan_started(plan=row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(
            data=RunPlanStartOut(
                plan=self._plan_out(row),
                run=run,
                run_token=token,
                run_id=run.id,
            ),
            run_id=run.id,
            project_id=row.project_id,
        )

    def get(self, run_plan_id: int, *, project_id: int | None = None) -> RunPlanOut:
        row = self._fetch_plan(run_plan_id)
        self._require_plan_project(row, project_id)
        return self._plan_out(row)

    def get_step(
        self,
        run_plan_id: int,
        step_id: str,
        *,
        project_id: int | None = None,
        full_context: bool = False,
    ) -> RunPlanStepOut:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        step = self._fetch_step(run_plan_id, step_id)
        return self._step_out(step, plan, full_context=full_context)

    def require_direct_step_control(
        self, run_plan_id: int, *, project_id: int | None, correction: bool = False
    ) -> None:
        """A direct terminal command may not race the delivery controller."""
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        self._require_project(plan.project_id)
        task = self._s.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == plan.project_id,
                TrackerTask.key == f"workflow-{run_plan_id}",
            )
        ).first()
        if task is not None:
            # Only tracker.reopen has the existing assigned correction exception.
            _sym("TrackerRepository")._check_delivery_edit(task, taking_work=not correction)

    def validate_delivery_controller(
        self, *, run_plan_id: int, project_id: int, run_id: int | None
    ) -> None:
        """Validate the daemon-held binding before automatic task work executes."""
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        self._require_bound_run(plan, run_id)
        if plan.status != RunPlanStatus.STARTED:
            raise ValidationError("Automatic delivery requires a started run plan")

    def check_consistency(
        self,
        run_plan_id: int,
        *,
        project_id: int | None = None,
    ) -> RunPlanConsistencyOut:
        row = self._fetch_plan(run_plan_id)
        self._require_plan_project(row, project_id)
        return RunPlanLifecycleReconciler(self._s).check_plan(row)

    def recover(
        self,
        *,
        run_plan_id: int,
        step_id: str,
        step_status: RunPlanStepStatus = RunPlanStepStatus.BLOCKED,
        project_id: int | None = None,
        reason: str | None = None,
        actor: str | None = None,
        result_json: dict[str, Any] | None = None,
        error: str | None = None,
        commit: bool = True,
    ) -> Envelope[RunPlanOut]:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        step = self._fetch_step(run_plan_id, step_id)
        if result_json is not None:
            _ensure_no_secrets(result_json, label="run plan recovery result")
        if error is not None:
            _ensure_no_secrets({"error": error}, label="run plan recovery error")
        if reason is not None:
            _ensure_no_secrets({"reason": reason}, label="run plan recovery reason")
        RunPlanLifecycleReconciler(self._s).recover_plan(
            plan,
            step=step,
            step_status=step_status,
            result_json=_jsonable(result_json) if result_json is not None else None,
            error=error,
            reason=reason,
            actor=actor,
        )
        if commit:
            self._s.commit()
            self._s.refresh(plan)
        else:
            self._s.flush()
        return Envelope(data=self._plan_out(plan), run_id=plan.run_id, project_id=plan.project_id)

    def reopen(
        self,
        *,
        run_plan_id: int,
        project_id: int | None = None,
        step_id: str | None = None,
        reason: str,
        actor: str | None = None,
        commit: bool = True,
    ) -> Envelope[RunPlanReopenOut]:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        # Dispatcher admission may precede a committed cleanup fence. Reopen
        # is a new producer of running work, including through tracker.reopen.
        self._require_project(plan.project_id)
        reason = str(reason or "").strip()
        if not reason:
            raise ValidationError("reason is required to reopen a run plan")
        _ensure_no_secrets({"reason": reason}, label="run plan reopen reason")
        if actor is not None:
            _ensure_no_secrets({"actor": actor}, label="run plan reopen actor")
        if plan.status == RunPlanStatus.DRAFT:
            raise ConflictError(
                "draft run plans have not started; use runPlan.start",
                data={
                    "run_plan_id": run_plan_id,
                    "status": plan.status.value,
                    "next_operations": ["runPlan.start"],
                },
            )

        steps = self._step_rows(plan.id)
        if not steps:
            raise ConflictError(
                "run plan has no steps to reopen",
                data={"run_plan_id": run_plan_id},
            )
        step = self._reopen_step(steps, step_id=step_id)
        run = self._linked_run_for_reopen(plan)
        now = _utcnow()

        previous_plan_status = plan.status.value
        previous_run_status = run.status.value
        plan.status = RunPlanStatus.STARTED
        plan.completed_at = None
        plan.updated_at = now
        plan.metadata_json = self._reopen_plan_metadata(
            plan.metadata_json,
            reason=reason,
            actor=actor,
            reopened_at=now,
            previous_plan_status=previous_plan_status,
            previous_run_status=previous_run_status,
            step_id=step.step_id,
        )
        self._s.add(plan)

        if not run.client_session_id:
            run.client_session_id = _token()
        run.status = RunStatus.RUNNING
        run.error = None
        run.ended_at = None
        run.heartbeat_at = now
        run.last_step = step.step_id
        run.last_step_at = now
        run.metadata_json = self._reopen_run_metadata(
            run.metadata_json,
            plan=plan,
            reason=reason,
            actor=actor,
            reopened_at=now,
        )
        self._s.add(run)

        reset_step_ids: list[str] = []
        for item in steps:
            if item.position < step.position:
                continue
            reset_step_ids.append(item.step_id)
            item.status = RunPlanStepStatus.PENDING
            item.result_json = None
            item.error = None
            item.claimed_by = None
            item.claimed_at = None
            item.started_at = None
            item.completed_at = None
            item.updated_at = now
            self._s.add(item)

        _sym("TrackerRepository")(self._s).mirror_run_plan_reopened(
            plan=plan,
            steps=steps,
            actor=actor,
            reason=reason,
        )
        if commit:
            self._s.commit()
            self._s.refresh(plan)
            self._s.refresh(run)
        else:
            self._s.flush()
        return Envelope(
            data=RunPlanReopenOut(
                plan=self._plan_out(plan),
                run=RunOut.model_validate(run),
                run_token=run.client_session_id or "",
                run_id=_required_id(run.id),
                reopened_step_id=step.step_id,
                reset_step_ids=reset_step_ids,
                next_operations=[
                    "runPlan.claimStep",
                    "tracker.get",
                    "tracker.createTicket",
                ],
            ),
            run_id=run.id,
            project_id=plan.project_id,
        )

    def list(
        self,
        *,
        project_id: int | None = None,
        run_id: int | None = None,
        status: RunPlanStatus | None = None,
        template_key: str | None = None,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[RunPlanSummaryOut]:
        stmt = select(RunPlan)
        if project_id is not None:
            stmt = stmt.where(RunPlan.project_id == project_id)
        if run_id is not None:
            stmt = stmt.where(RunPlan.run_id == run_id)
        if status is not None:
            stmt = stmt.where(RunPlan.status == status)
        if template_key is not None:
            stmt = stmt.where(RunPlan.template_key == template_key)
        return cursor_paginate_desc(
            self._s,
            stmt,
            id_col=RunPlan.id,
            limit=limit,
            after_id=after_id,
            converter=RunPlanSummaryOut.model_validate,
        )

    def update(
        self,
        *,
        run_plan_id: int,
        metadata_json: dict[str, Any] | None = None,
        approval_key: str | None = None,
        approval_status: ApprovalRequestStatus | None = None,
        decided_by: str | None = None,
        decision_json: dict[str, Any] | None = None,
        project_id: int | None = None,
    ) -> Envelope[RunPlanOut]:
        row = self._fetch_plan(run_plan_id)
        self._require_plan_project(row, project_id)
        # Validate the complete patch before dirtying ORM rows. A caller may commit
        # this session after a rejection, including operation idempotency cleanup.
        if metadata_json is not None:
            _ensure_no_secrets(
                {"metadata_json": metadata_json}, label="run plan metadata", workflow_metadata=True
            )
            metadata_json = _jsonable(metadata_json)
        approval = None
        if approval_key is not None or approval_status is not None:
            if approval_key is None or approval_status is None:
                raise ValidationError("approval_key and approval_status must be passed together")
            approval = self._fetch_approval(run_plan_id, approval_key)
            if approval.status != approval_status:
                validate_transition(
                    approval.status,
                    approval_status,
                    APPROVAL_REQUEST_STATUS_TRANSITIONS,
                    label="approval_request.status",
                )
            if decision_json is not None:
                accounting_fields = ("prior_tokens", "cumulative_planning_exposure_tokens")
                invalid_paths = [
                    f"$.{key}"
                    for key in accounting_fields
                    if key in decision_json
                    and (
                        type(decision_json[key]) is not int
                        or not 0 <= decision_json[key] <= 2**53 - 1
                    )
                ]
                if invalid_paths:
                    raise ValidationError(
                        "approval accounting fields must be integers from 0 through "
                        "9007199254740991",
                        data={"paths": invalid_paths},
                    )
                _ensure_no_secrets(
                    {
                        key: value
                        for key, value in decision_json.items()
                        if key not in accounting_fields
                    },
                    label="approval decision",
                )
                decision_json = _jsonable(decision_json)

        changed = False
        now = _utcnow()
        if metadata_json is not None:
            current = dict(row.metadata_json or {})
            current.update(metadata_json)
            row.metadata_json = current
            changed = True
        if approval is not None:
            assert approval_status is not None
            if approval.status != approval_status:
                approval.status = approval_status
                approval.decided_at = now
                approval.decided_by = decided_by
            if decision_json is not None:
                approval.decision_json = decision_json
            approval.updated_at = now
            self._s.add(approval)
            changed = True
        if changed:
            row.updated_at = now
            self._s.add(row)
            self._s.commit()
            self._s.refresh(row)
        return Envelope(data=self._plan_out(row), run_id=row.run_id, project_id=row.project_id)

    def abort(
        self,
        *,
        run_plan_id: int,
        project_id: int | None = None,
        reason: str | None = None,
        actor: str | None = None,
        commit: bool = True,
    ) -> Envelope[RunPlanOut]:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        if plan.status == RunPlanStatus.COMPLETED:
            raise ConflictError(
                "completed run plans cannot be aborted",
                data={"run_plan_id": run_plan_id, "status": plan.status.value},
            )
        if reason is not None:
            _ensure_no_secrets({"reason": reason}, label="run plan abort reason")
        RunPlanLifecycleReconciler(self._s).abort_plan(
            plan,
            reason=reason,
            actor=actor,
            linked_run_error="run-plan-aborted",
            allow_failed=True,
        )
        if commit:
            self._s.commit()
            self._s.refresh(plan)
        else:
            self._s.flush()
        return Envelope(data=self._plan_out(plan), run_id=plan.run_id, project_id=plan.project_id)

    def claim_step(
        self,
        *,
        run_plan_id: int,
        run_id: int | None = None,
        step_id: str | None = None,
        claimed_by: str | None = None,
        project_id: int | None = None,
        _commit: bool = True,
    ) -> Envelope[RunPlanStepOut]:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        self._require_bound_run(plan, run_id)
        if plan.status != RunPlanStatus.STARTED:
            raise ConflictError(
                "run plan must be started before claiming steps",
                data={"run_plan_id": run_plan_id, "status": plan.status.value},
            )
        running_step = self._s.exec(
            select(RunPlanStep).where(
                RunPlanStep.run_plan_id == run_plan_id,
                RunPlanStep.status == RunPlanStepStatus.RUNNING,
            )
        ).first()
        if running_step is not None:
            raise ConflictError(
                "run plan already has a running step; record it before claiming another",
                data={
                    "run_plan_id": run_plan_id,
                    "step_id": running_step.step_id,
                    "status": running_step.status.value,
                },
            )
        step = self._next_step(run_plan_id, step_id)
        pending_approvals = [
            approval
            for approval in self._step_approvals(plan, step)
            if approval.status != ApprovalRequestStatus.APPROVED
        ]
        if pending_approvals:
            raise ConflictError(
                "step requires approval before it can be claimed",
                data={
                    "run_plan_id": run_plan_id,
                    "step_id": step.step_id,
                    "approval_keys": [item.approval_key for item in pending_approvals],
                },
            )
        validate_transition(
            step.status,
            RunPlanStepStatus.RUNNING,
            RUN_PLAN_STEP_STATUS_TRANSITIONS,
            label="run_plan_step.status",
        )
        now = _utcnow()
        step.status = RunPlanStepStatus.RUNNING
        step.claimed_by = claimed_by
        step.claimed_at = now
        step.started_at = now
        step.updated_at = now
        plan.updated_at = now
        self._s.add(step)
        self._s.add(plan)
        self._touch_linked_run(plan, step_id=step.step_id, now=now)
        _sym("TrackerRepository")(self._s).mirror_run_plan_step_claimed(plan=plan, step=step)
        if _commit:
            self._s.commit()
            self._s.refresh(step)
        else:
            self._s.flush()
        return Envelope(
            data=self._step_out(step, plan),
            run_id=plan.run_id,
            project_id=plan.project_id,
        )

    def record_step(
        self,
        *,
        run_plan_id: int,
        run_id: int | None = None,
        step_id: str,
        status: RunPlanStepStatus,
        result_json: dict[str, Any] | None = None,
        error: str | None = None,
        project_id: int | None = None,
        _commit: bool = True,
    ) -> Envelope[RunPlanOut]:
        plan = self._fetch_plan(run_plan_id)
        self._require_plan_project(plan, project_id)
        self._require_bound_run(plan, run_id)
        if plan.status != RunPlanStatus.STARTED:
            raise ConflictError(
                "run plan must be started before recording steps",
                data={
                    "run_plan_id": run_plan_id,
                    "step_id": step_id,
                    "status": plan.status.value,
                    "repair": "Read runPlan.getStep and verify the plan has started.",
                },
            )
        step = self._fetch_step(run_plan_id, step_id)
        if step.status != RunPlanStepStatus.RUNNING:
            repair = "Read runPlan.getStep with run_plan_id and step_id. "
            if step.status == RunPlanStepStatus.PENDING:
                repair += "If eligible, use runPlan.claimStep with run_id beside arguments."
            elif step.status == RunPlanStepStatus.BLOCKED:
                repair += (
                    "After resolving the blocker, explicitly reclaim the eligible step "
                    "by step_id with runPlan.claimStep and run_id beside arguments."
                )
            else:
                repair += "Inspect the recorded outcome. Do not replay the write."
            raise ConflictError(
                "run plan step must be running before recording a terminal result",
                data={
                    "run_plan_id": run_plan_id,
                    "step_id": step_id,
                    "status": step.status.value,
                    "repair": repair,
                },
            )
        if status not in {
            RunPlanStepStatus.SUCCESS,
            RunPlanStepStatus.FAILED,
            RunPlanStepStatus.SKIPPED,
            RunPlanStepStatus.BLOCKED,
        }:
            raise ValidationError(
                "record_step status must be success, failed, skipped, or blocked",
                data={"status": status.value},
            )
        if result_json is not None:
            _ensure_no_secrets(result_json, label="run plan step result")
        if error is not None:
            _ensure_no_secrets({"error": error}, label="run plan step error")
        if status in {RunPlanStepStatus.SUCCESS, RunPlanStepStatus.SKIPPED}:
            self._ensure_no_running_step_actions(plan, step)
        if status == RunPlanStepStatus.SUCCESS:
            self._ensure_dependencies_complete(run_plan_id, step)
            validate_step_expected_outputs(step, result_json, steps=self._step_rows(run_plan_id))
        validate_transition(
            step.status,
            status,
            RUN_PLAN_STEP_STATUS_TRANSITIONS,
            label="run_plan_step.status",
        )
        now = _utcnow()
        step.status = status
        step.result_json = _jsonable(result_json) if result_json is not None else None
        step.error = error
        step.completed_at = None if status == RunPlanStepStatus.BLOCKED else now
        step.updated_at = now
        plan.updated_at = now
        self._s.add(step)
        self._s.add(plan)
        self._touch_linked_run(plan, step_id=step.step_id, now=now)
        _sym("TrackerRepository")(self._s).mirror_run_plan_step_recorded(plan=plan, step=step)
        self._sync_terminal_status(plan, status, now=now)
        if _commit:
            self._s.commit()
        else:
            self._s.flush()
        self._s.refresh(plan)
        return Envelope(data=self._plan_out(plan), run_id=plan.run_id, project_id=plan.project_id)

    def _ensure_no_running_step_actions(self, plan: RunPlan, step: RunPlanStep) -> None:
        action_call_ids = [
            _required_id(action_call_id)
            for action_call_id in self._s.exec(
                select(ActionCall.id)
                .where(
                    ActionCall.project_id == plan.project_id,
                    ActionCall.run_plan_id == plan.id,
                    ActionCall.run_plan_step_id == step.id,
                    ActionCall.status == ActionCallStatus.RUNNING,
                )
                .order_by(col(ActionCall.id))
            )
        ]
        if action_call_ids:
            raise ValidationError(
                "run plan step action calls are still running; poll them before recording "
                "success or skipped",
                data={
                    "project_id": plan.project_id,
                    "run_plan_id": plan.id,
                    "step_id": step.step_id,
                    "action_call_ids": action_call_ids,
                    "pending_actions": [
                        {
                            "action_call_id": action_call_id,
                            "poll_operation": "actionCall.get",
                            "poll_arguments": {"action_call_id": action_call_id},
                        }
                        for action_call_id in action_call_ids
                    ],
                    "next_operations": ["actionCall.get", "runPlan.recordStep"],
                },
            )

    def _sync_terminal_status(
        self,
        plan: RunPlan,
        latest_step_status: RunPlanStepStatus,
        *,
        now: datetime,
    ) -> None:
        if latest_step_status == RunPlanStepStatus.FAILED:
            RunPlanLifecycleReconciler(self._s).complete_plan(
                plan,
                run_status=RunStatus.FAILED,
                error="run-plan-step-failed",
                now=now,
            )
            return
        steps = self._step_rows(plan.id)
        if steps and all(step.status in TERMINAL_STEP_STATUSES for step in steps):
            RunPlanLifecycleReconciler(self._s).complete_plan(
                plan,
                run_status=RunStatus.SUCCESS,
                now=now,
            )

    def _touch_linked_run(
        self,
        plan: RunPlan,
        *,
        step_id: str | None,
        now: datetime,
    ) -> None:
        if plan.run_id is None:
            return
        run = self._s.get(Run, plan.run_id)
        if run is None or run.status != RunStatus.RUNNING:
            return
        run.heartbeat_at = now
        run.last_step = step_id
        run.last_step_at = now
        self._s.add(run)

    def _linked_run_for_reopen(self, plan: RunPlan) -> Run:
        if plan.run_id is None:
            raise ConflictError(
                "run plan has no linked audit run to reopen",
                data={
                    "run_plan_id": plan.id,
                    "status": plan.status.value,
                    "next_operations": ["runPlan.get", "runPlan.start"],
                },
            )
        run = self._s.get(Run, plan.run_id)
        if run is None:
            raise ConflictError(
                "linked audit run was not found",
                data={
                    "run_plan_id": plan.id,
                    "run_id": plan.run_id,
                    "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
                },
            )
        return run

    def _reopen_step(
        self,
        steps: builtins.list[RunPlanStep],
        *,
        step_id: str | None,
    ) -> RunPlanStep:
        if step_id is not None:
            for step in steps:
                if step.step_id == step_id:
                    return step
            raise NotFoundError(
                "run plan step not found",
                data={"step_id": step_id, "available_step_ids": [step.step_id for step in steps]},
            )
        failed_or_blocked = next(
            (
                step
                for step in sorted(steps, key=lambda item: item.position)
                if step.status in {RunPlanStepStatus.FAILED, RunPlanStepStatus.BLOCKED}
            ),
            None,
        )
        if failed_or_blocked is not None:
            return failed_or_blocked
        return max(steps, key=lambda item: item.position)

    def _reopen_plan_metadata(
        self,
        metadata_json: dict[str, Any] | None,
        *,
        reason: str,
        actor: str | None,
        reopened_at: datetime,
        previous_plan_status: str,
        previous_run_status: str,
        step_id: str,
    ) -> dict[str, Any]:
        current = _jsonable(metadata_json or {})
        history = current.get("reopen_history")
        if not isinstance(history, list):
            history = []
        history.append(
            {
                "reopened_at": reopened_at.isoformat(),
                "reason": reason,
                "actor": actor,
                "previous_plan_status": previous_plan_status,
                "previous_run_status": previous_run_status,
                "step_id": step_id,
            }
        )
        current.update(
            {
                "reopen_history": history[-25:],
                "last_reopened_at": reopened_at.isoformat(),
                "last_reopen_reason": reason,
                "last_reopened_by": actor,
                "last_reopened_step_id": step_id,
            }
        )
        return current

    def _reopen_run_metadata(
        self,
        metadata_json: dict[str, Any] | None,
        *,
        plan: RunPlan,
        reason: str,
        actor: str | None,
        reopened_at: datetime,
    ) -> dict[str, Any]:
        current = _jsonable(metadata_json or {})
        current.update(
            {
                "stackos_type": "run-plan",
                "run_plan_id": plan.id,
                "reopened_at": reopened_at.isoformat(),
                "reopen_reason": reason,
                "reopened_by": actor,
            }
        )
        return current

    def _load_template(
        self,
        *,
        key: str,
        project_id: int | None,
        repo_root: str | None,
        plugin_slug: str | None,
        source: str | None,
    ) -> LoadedWorkflowTemplate:
        return WorkflowTemplateLoader(self._s).describe_template(
            key=key,
            project_id=project_id,
            repo_root=repo_root,
            plugin_slug=plugin_slug,
            source=source,
        )

    def _require_project(self, project_id: int, *, reserve: bool = True) -> None:
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(self._s).require_available(project_id, reserve=reserve)

    @staticmethod
    def _require_plan_project(plan: RunPlan, project_id: int | None) -> None:
        if project_id is None or plan.project_id == project_id:
            return
        raise NotFoundError(
            f"run plan {plan.id} not found in project {project_id}",
            data={"project_id": project_id, "run_plan_id": plan.id},
        )

    def _require_context_snapshot(self, project_id: int, snapshot_id: int) -> None:
        row = self._s.get(ContextSnapshot, snapshot_id)
        if row is None or row.project_id != project_id:
            raise NotFoundError(
                f"context snapshot {snapshot_id} not found in project {project_id}",
                data={"project_id": project_id, "context_snapshot_id": snapshot_id},
            )

    def _require_bound_run(self, plan: RunPlan, run_id: int | None) -> None:
        if plan.run_id is None:
            raise ConflictError(
                "run plan is not linked to a run",
                data={"run_plan_id": plan.id, "status": plan.status.value},
            )
        if run_id != plan.run_id:
            raise ConflictError(
                "run token is not bound to this run plan",
                data={"run_plan_id": plan.id, "run_id": run_id, "expected_run_id": plan.run_id},
            )
        run = self._s.get(Run, plan.run_id)
        if run is None:
            raise ConflictError(
                "linked run for this run plan is missing",
                data={
                    "run_plan_id": plan.id,
                    "run_id": plan.run_id,
                    "next_operations": ["runPlan.checkConsistency"],
                },
            )
        if run.status != RunStatus.RUNNING:
            raise ConflictError(
                "linked run is not running; reconcile the run plan before recording "
                "workflow progress",
                data={
                    "run_plan_id": plan.id,
                    "run_id": run.id,
                    "run_status": run.status.value,
                    "run_error": run.error,
                    "next_operations": ["runPlan.checkConsistency"],
                },
            )

    def _fetch_plan(self, run_plan_id: int) -> RunPlan:
        row = self._s.get(RunPlan, run_plan_id)
        if row is None:
            raise NotFoundError(f"run plan {run_plan_id} not found")
        return row

    def _fetch_step(self, run_plan_id: int, step_id: str) -> RunPlanStep:
        row = self._s.exec(
            select(RunPlanStep).where(
                RunPlanStep.run_plan_id == run_plan_id,
                RunPlanStep.step_id == step_id,
            )
        ).first()
        if row is None:
            raise NotFoundError(
                f"run plan step {step_id!r} not found",
                data={"run_plan_id": run_plan_id, "step_id": step_id},
            )
        return row

    def _fetch_approval(self, run_plan_id: int, approval_key: str) -> ApprovalRequest:
        row = self._s.exec(
            select(ApprovalRequest).where(
                ApprovalRequest.run_plan_id == run_plan_id,
                ApprovalRequest.approval_key == approval_key,
            )
        ).first()
        if row is None:
            raise NotFoundError(
                f"approval {approval_key!r} not found",
                data={"run_plan_id": run_plan_id, "approval_key": approval_key},
            )
        return row

    def _next_step(self, run_plan_id: int, step_id: str | None) -> RunPlanStep:
        if step_id is not None:
            step = self._fetch_step(run_plan_id, step_id)
            self._ensure_dependencies_complete(run_plan_id, step)
            return step
        rows = self._step_rows(run_plan_id)
        completed = completed_dependency_step_ids(rows)
        for step in rows:
            if step.status != RunPlanStepStatus.PENDING:
                continue
            if all(dep in completed for dep in transitive_step_dependencies(rows, step)):
                return step
        raise NotFoundError(
            "no claimable run plan step found",
            data={"run_plan_id": run_plan_id},
        )

    def _ensure_dependencies_complete(self, run_plan_id: int, step: RunPlanStep) -> None:
        rows = self._step_rows(run_plan_id)
        missing = incomplete_step_dependencies(rows, step)
        if missing:
            raise ConflictError(
                "run plan step dependencies are not complete",
                data={"run_plan_id": run_plan_id, "step_id": step.step_id, "missing": missing},
            )

    def _step_approvals(self, plan: RunPlan, step: RunPlanStep) -> builtins.list[ApprovalRequest]:
        """Use the same relevant records for claim gates and dispatch context."""
        rows = self._s.exec(
            select(ApprovalRequest)
            .where(
                col(ApprovalRequest.run_plan_id) == plan.id,
                col(ApprovalRequest.project_id) == plan.project_id,
            )
            .order_by(col(ApprovalRequest.id).asc())
        ).all()
        approval_refs = set(step.approval_refs_json or [])
        return [
            row
            for row in rows
            if row.approval_key in approval_refs or row.run_plan_step_id == step.id
        ]

    def _step_rows(self, run_plan_id: int | None) -> builtins.list[RunPlanStep]:
        if run_plan_id is None:
            return []
        return list(
            self._s.exec(
                select(RunPlanStep)
                .where(col(RunPlanStep.run_plan_id) == run_plan_id)
                .order_by(col(RunPlanStep.position).asc())
            ).all()
        )

    def _approval_rows(self, run_plan_id: int | None) -> builtins.list[ApprovalRequest]:
        if run_plan_id is None:
            return []
        return list(
            self._s.exec(
                select(ApprovalRequest)
                .where(col(ApprovalRequest.run_plan_id) == run_plan_id)
                .order_by(col(ApprovalRequest.id).asc())
            ).all()
        )

    def _step_out(
        self,
        step: RunPlanStep,
        plan: RunPlan | None = None,
        *,
        all_steps: builtins.list[RunPlanStep] | None = None,
        workflow_contract: RunPlanWorkflowContractOut | None = None,
        full_context: bool = False,
    ) -> RunPlanStepOut:
        data = RunPlanStepOut.model_validate(step)
        if plan is None:
            plan = self._s.get(RunPlan, step.run_plan_id)
        if plan is not None:
            data.approval_requests = [
                ApprovalRequestOut.model_validate(approval)
                for approval in self._step_approvals(plan, step)
            ]
            data.workflow_contract = workflow_contract or inspect_workflow_contract(self._s, plan)
            data.allowed_tools = sorted(
                allowed_tools_for_run_plan_step(
                    plan.grant_snapshot_json,
                    step_id=step.step_id,
                )
            )
            data.action_execution_guidance = step_action_execution_guidance(
                step=step,
                plan=plan,
                allowed_tools=data.allowed_tools,
            )
            if step.status == "running":
                input_values = {
                    input_ref: plan.inputs_json[input_ref]
                    for input_ref in (step.input_refs_json or [])
                    if input_ref in plan.inputs_json
                }
                bounded_inputs, inputs_truncated = bounded_step_payload(
                    input_values,
                    recovery="Call runPlan.get with response_mode=raw for complete run inputs.",
                )
                data.input_values_json = bounded_inputs or {}
                data.step_context_json, context_truncated = bounded_step_payload(
                    plan.selected_context_json,
                    recovery=(
                        "Call runPlan.get with response_mode=raw for complete selected context."
                    ),
                )
                data.input_context_truncated = inputs_truncated or context_truncated
                if full_context:
                    data.input_values_json = _jsonable(input_values)
                    data.step_context_json = _jsonable(plan.selected_context_json)
                    data.input_context_truncated = False
        data.direct_dependency_handoffs = direct_dependency_handoffs(
            step,
            all_steps=all_steps or self._step_rows(step.run_plan_id),
            full_context=full_context,
        )
        return data

    def _plan_out(self, row: RunPlan) -> RunPlanOut:
        data = RunPlanOut.model_validate(row)
        data.workflow_contract = inspect_workflow_contract(self._s, row)
        step_rows = self._step_rows(row.id)
        data.steps = [
            self._step_out(step, row, all_steps=step_rows, workflow_contract=data.workflow_contract)
            for step in step_rows
        ]
        data.approval_requests = [
            ApprovalRequestOut.model_validate(item) for item in self._approval_rows(row.id)
        ]
        data.consistency_issues = RunPlanLifecycleReconciler(self._s).consistency_issues(row)
        return data


__all__ = [
    "RUN_PLAN_CONTROLLER_SKILL",
    "ApprovalRequestOut",
    "RunPlanConsistencyIssueOut",
    "RunPlanConsistencyOut",
    "RunPlanOut",
    "RunPlanReopenOut",
    "RunPlanRepository",
    "RunPlanStartOut",
    "RunPlanStepHandoffOut",
    "RunPlanStepOut",
    "RunPlanSummaryOut",
]
