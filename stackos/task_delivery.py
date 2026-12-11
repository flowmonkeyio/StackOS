"""Dependency-driven task execution; compatibility facade over ``stackos.delivery``."""

from __future__ import annotations

from typing import Any

from stackos.delivery.abort import (
    abort_audit_run as abort_audit_run,
)
from stackos.delivery.abort import (
    abort_run_plan as abort_run_plan,
)
from stackos.delivery.abort import (
    begin_manual_task_rejection,
    delivery_mode,
    detached_delivery_ctx,
    finish_manual_task_rejection,
    retire_cancelled_invocations,
    session_target,
)
from stackos.delivery.abort import (
    reject_manual_task_delivery as reject_manual_task_delivery,
)
from stackos.delivery.capacity import (
    admission_id,
    bound_session_factory,
    continue_delivery_task,
    lock_delivery_admission,
    queue_delivery,
    release_delivery_slot,
    request_delivery_drain,
    reserve_delivery,
    retain_reservation,
)
from stackos.delivery.capacity import (
    continue_delivery as continue_delivery,
)
from stackos.delivery.capacity import (
    delivery_capacity as delivery_capacity,
)
from stackos.delivery.capacity import (
    drain_delivery as drain_delivery,
)
from stackos.delivery.capacity import (
    missed_delivery_job as missed_delivery_job,
)
from stackos.delivery.capacity import (
    release_delivery as release_delivery,
)
from stackos.delivery.connected import (
    connection_execution_state as connection_execution_state,
)
from stackos.delivery.connected import (
    mark_interrupted_connected_deliveries as mark_interrupted_connected_deliveries,
)
from stackos.delivery.connected import (
    reconcile_connected_delivery as reconcile_connected_delivery,
)
from stackos.delivery.connected import (
    run_connected_agent,
)
from stackos.delivery.execution import (
    start_delivery as start_delivery,
)
from stackos.delivery.execution import (
    validate_start_placement,
)
from stackos.delivery.loop import (
    run_delivery as run_delivery,
)
from stackos.delivery.loop import (
    run_delivery_body,
)
from stackos.delivery.managed_upgrade import (
    checkpoint_task,
    retained_lifetime_error,
    ticket_agents,
    upgrade_authority_digest,
    upgrade_checkpoint,
    upgrade_evidence,
    upgrade_evidence_digest,
    upgrade_settings_digest,
    validate_upgrade_checkpoint,
)
from stackos.delivery.managed_upgrade import (
    finish_managed_upgrade as finish_managed_upgrade,
)
from stackos.delivery.managed_upgrade import (
    prepare_managed_upgrade as prepare_managed_upgrade,
)
from stackos.delivery.receipts import (
    archive_attempt,
    receipt,
    record_execution_transition,
    record_native_session,
    refresh_runtime_evidence,
    retain_account_interruption,
    runtime_checkpoint,
    save_evidence,
)
from stackos.delivery.roles import (
    _INVALID_AGENT_ROLE_DETAIL as _INVALID_AGENT_ROLE_DETAIL,
)
from stackos.delivery.roles import (
    _INVALID_DELIVERY_AGENT_DETAIL as _INVALID_DELIVERY_AGENT_DETAIL,
)
from stackos.delivery.roles import (
    _INVALID_REVIEW_AGENT_DETAIL as _INVALID_REVIEW_AGENT_DETAIL,
)
from stackos.delivery.roles import (
    ACTOR as ACTOR,
)
from stackos.delivery.roles import (
    LAUNCH_AUTHORITY_BOUNDARY as LAUNCH_AUTHORITY_BOUNDARY,
)
from stackos.delivery.roles import (
    MAX_REPAIR_PASSES as MAX_REPAIR_PASSES,
)
from stackos.delivery.roles import (
    ORDINARY_CANDIDATE_OUTPUT_CONTRACT as ORDINARY_CANDIDATE_OUTPUT_CONTRACT,
)
from stackos.delivery.roles import (
    RESULT_SCHEMA as RESULT_SCHEMA,
)
from stackos.delivery.roles import (
    assignment_error,
    assignment_occurrence,
    invalid_agent_role_detail,
    phase_agent,
    prepare_report_correction,
    project_agent_source,
    prompt_copy,
    relevant_receipts,
    report_correction_instruction,
    report_fields_only,
    report_labels_only,
    report_structure_diagnostics,
    reporting_basis,
    result_outputs,
    ticket_evidence_ref,
    ticket_prompt_copy,
    ticket_role,
    validate_agent_assignments,
    validate_execution_requirements,
    validate_ticket_execution,
    work_prompt_copy,
)
from stackos.delivery.roles import (
    resolve_delivery_settings as resolve_delivery_settings,
)
from stackos.delivery.roles import (
    workflow_agent_assignments as workflow_agent_assignments,
)
from stackos.delivery.selection import (
    candidate_reconciliation_replay,
    delivery_active,
    descendants,
    excluded_child,
    get_task,
    no_ready_context,
    prepare_candidate_reconciliation,
    prepare_review_replacement,
    replacement_error,
    review_replacement_replay,
    select_work,
    stop_context,
    update_delivery,
    workflow_scope,
    workflow_step,
)
from stackos.delivery.worktree import (
    archive_directory,
    baseline,
    candidate_commit,
    committed_head,
    evidence_only_candidate,
    launch_baseline,
    owned_work_receipt,
    recovery_review_present,
    require_delivery_directory,
    retain_directory,
    retain_mcp_config,
    run_git,
    same_directory,
    snapshot_integrity,
    worktree_snapshot,
)
from stackos.host_mcp.agent_execution import (
    ManagedProcessControl as ManagedProcessControl,
)
from stackos.host_mcp.agent_execution import (
    managed_launch_lock as managed_launch_lock,
)
from stackos.host_mcp.result import (
    validate_agent_result as validate_agent_result,
)
from stackos.host_mcp.service import (
    agent_review_sandbox as agent_review_sandbox,
)
from stackos.host_mcp.service import (
    agent_selection_error as agent_selection_error,
)
from stackos.host_mcp.service import (
    cancel_task_invocations as cancel_task_invocations,
)
from stackos.host_mcp.service import (
    retire_invocation as retire_invocation,
)
from stackos.host_mcp.service import (
    run_agent as run_agent,
)
from stackos.logging import get_logger
from stackos.repositories.tracker.setup import (
    _delivery_role_defaults as _delivery_role_defaults,
)
from stackos.task_candidates import (
    archive_candidate as archive_candidate,
)
from stackos.task_candidates import (
    archive_source_digest as archive_source_digest,
)
from stackos.workflows.run_plan_schema import (
    find_run_plan_secret_findings as find_run_plan_secret_findings,
)

# Facade aliases preserving legacy private imports and monkeypatch seams.
_admission_id = admission_id
_bound_session_factory = bound_session_factory
_continue_delivery_task = continue_delivery_task
_lock_delivery_admission = lock_delivery_admission
_queue_delivery = queue_delivery
_release_delivery_slot = release_delivery_slot
_request_delivery_drain = request_delivery_drain
_reserve_delivery = reserve_delivery
_retain_reservation = retain_reservation
_run_connected_agent = run_connected_agent
_checkpoint_task = checkpoint_task
_retained_lifetime_error = retained_lifetime_error
_ticket_agents = ticket_agents
_upgrade_authority_digest = upgrade_authority_digest
_upgrade_checkpoint = upgrade_checkpoint
_upgrade_evidence = upgrade_evidence
_upgrade_evidence_digest = upgrade_evidence_digest
_upgrade_settings_digest = upgrade_settings_digest
_validate_upgrade_checkpoint = validate_upgrade_checkpoint
_assignment_error = assignment_error
_assignment_occurrence = assignment_occurrence
_invalid_agent_role_detail = invalid_agent_role_detail
_phase_agent = phase_agent
_prepare_report_correction = prepare_report_correction
_project_agent_source = project_agent_source
_prompt_copy = prompt_copy
_relevant_receipts = relevant_receipts
_report_correction_instruction = report_correction_instruction
_report_fields_only = report_fields_only
_report_labels_only = report_labels_only
_report_structure_diagnostics = report_structure_diagnostics
_reporting_basis = reporting_basis
_result_outputs = result_outputs
_ticket_evidence_ref = ticket_evidence_ref
_ticket_prompt_copy = ticket_prompt_copy
_ticket_role = ticket_role
_validate_agent_assignments = validate_agent_assignments
_validate_execution_requirements = validate_execution_requirements
_validate_ticket_execution = validate_ticket_execution
_work_prompt_copy = work_prompt_copy
_archive_directory = archive_directory
_baseline = baseline
_candidate_commit = candidate_commit
_committed_head = committed_head
_evidence_only_candidate = evidence_only_candidate
_launch_baseline = launch_baseline
_owned_work_receipt = owned_work_receipt
_recovery_review_present = recovery_review_present
_require_delivery_directory = require_delivery_directory
_retain_directory = retain_directory
_retain_mcp_config = retain_mcp_config
_git = run_git
_same_directory = same_directory
_snapshot_integrity = snapshot_integrity
_worktree_snapshot = worktree_snapshot
_delivery_mode = delivery_mode
_session_target = session_target
_detached_delivery_ctx = detached_delivery_ctx
_begin_manual_task_rejection = begin_manual_task_rejection
_retire_cancelled_invocations = retire_cancelled_invocations
_finish_manual_task_rejection = finish_manual_task_rejection
_delivery_active = delivery_active
_workflow_scope = workflow_scope
_descendants = descendants
_workflow_step = workflow_step
_excluded_child = excluded_child
_select_work = select_work
_task = get_task
_update_delivery = update_delivery
_stop_context = stop_context
_no_ready_context = no_ready_context
_candidate_reconciliation_replay = candidate_reconciliation_replay
_prepare_candidate_reconciliation = prepare_candidate_reconciliation
_replacement_error = replacement_error
_review_replacement_replay = review_replacement_replay
_prepare_review_replacement = prepare_review_replacement
_receipt = receipt
_archive_attempt = archive_attempt
_save_evidence = save_evidence
_runtime_checkpoint = runtime_checkpoint
_refresh_runtime_evidence = refresh_runtime_evidence
_record_native_session = record_native_session
_retain_account_interruption = retain_account_interruption
_record_execution_transition = record_execution_transition
_validate_start_placement = validate_start_placement
_run_delivery_body = run_delivery_body

_log = get_logger("stackos.delivery")

_FACADE_ORIGINALS: dict[str, Any] = dict(globals())
