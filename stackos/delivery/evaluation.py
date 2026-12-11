"""Post-invocation result normalization, native session checks, and candidate evaluation."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from stackos.delivery._seam import resolve_seam
from stackos.delivery.roles import (
    MAX_REPAIR_PASSES,
    report_fields_only,
    report_labels_only,
    result_outputs,
)
from stackos.delivery.worktree import (
    archive_directory,
    candidate_commit,
    evidence_only_candidate,
    owned_work_receipt,
    run_git,
)
from stackos.host_mcp.result import AgentRunResult, normalize_usage, validate_agent_result
from stackos.repositories.base import ValidationError
from stackos.task_candidates import archive_candidate, archive_layout, archive_source_digest
from stackos.workflows.run_plan_schema import find_run_plan_secret_paths

if TYPE_CHECKING:
    from stackos.repositories.run_plan_views import RunPlanStepOut


@dataclass
class _ValidationTracker:
    code: str = "output_validation"
    evidence_only: bool = False


@dataclass
class EvaluatedPhaseOutcome:
    """Structured result of evaluating one delivery or review invocation."""

    valid: bool
    accepted: bool
    repair: bool
    decision: Any
    value: dict[str, Any]
    outputs: dict[str, Any]
    validation_error: str | None
    validation_code: str
    evidence_only: bool
    reconciliation: str | None


def normalize_phase_result(
    *,
    result: AgentRunResult,
    schema: dict[str, Any],
    host_key: str,
    agent: Mapping[str, Any],
    selected_role: str,
    phase: str,
    launch: dict[str, Any],
    occurrence: dict[str, Any],
    evidence: dict[str, Any],
    previous_usage: dict[str, Any] | None,
) -> AgentRunResult:
    """Validate raw agent output, normalize usage, and record the sanitized phase receipt."""
    validate_fn = resolve_seam(validate_agent_result, "validate_agent_result")
    outputs_fn = resolve_seam(result_outputs, "_result_outputs", "result_outputs")

    validated = validate_fn(result, schema, host_key)
    observed = evidence[phase]
    previous = previous_usage
    if restart_of := observed.get("execution", {}).get("restart_of"):
        previous = next(
            (
                item["receipt"].get("usage")
                for item in reversed(evidence.get("account_interruptions", []))
                if item["receipt"].get("execution", {}).get("invocation_id") == restart_of
            ),
            None,
        )
    final_usage = normalize_usage(
        validated.usage,
        session_id=validated.thread_id,
        resumed=bool(observed.get("launch", {}).get("resume_thread_id")),
        previous=previous,
    )
    if (
        final_usage["status"] != "measured"
        and observed.get("usage", {}).get("status") == "measured"
    ):
        final_usage = observed["usage"]
    result_evidence = asdict(validated)
    if validated.result is not None:
        # Every lifetime path below can persist this observation,
        # including cancellation/reopen and nonzero native exits.
        # Inspect decoded output with the shared guard before any
        # receipt write; redacting its encoded text can leave raw
        # dictionary keys behind. Keep the original for canonical
        # validation, and retain safe results without rewriting them.
        try:
            receipt_outputs = outputs_fn(validated.result["outputs"])
        except (KeyError, TypeError, ValueError):
            result_evidence["result"] = None
            result_evidence["result_omitted"] = "unparseable_outputs"
        else:
            if find_run_plan_secret_paths(receipt_outputs):
                result_evidence["result"] = None
                result_evidence["result_omitted"] = "raw_secret"
    evidence[phase] = {
        "agent": agent["name"],
        "selected_role": selected_role,
        "launch": launch,
        "occurrence": occurrence,
        **result_evidence,
        **({"finished_at": observed["finished_at"]} if "finished_at" in observed else {}),
        **({"execution": observed["execution"]} if "execution" in observed else {}),
        "usage": final_usage,
        "validated_outcome": None,
    }
    return validated


def _validate_native_session(
    *,
    result: AgentRunResult,
    phase: str,
    host_key: str,
    identity: dict[str, Any],
    session_snapshot: dict[str, Any],
    resume_thread_id: str | None,
    evidence: dict[str, Any],
    sessions: dict[str, Any],
) -> None:
    thread_id = result.thread_id
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValidationError("Agent must return a native session ID")
    if resume_thread_id is not None and thread_id != resume_thread_id:
        raise ValidationError("Native session resume identity mismatch")
    other_session = sessions.get("review" if phase == "delivery" else "delivery")
    if (
        other_session
        and host_key == other_session["host_key"]
        and thread_id == other_session["thread_id"]
    ):
        raise ValidationError("Delivery and review require distinct native sessions")
    if any(
        item.get("session", {}).get("host_key") == host_key
        and item.get("session", {}).get("thread_id") == thread_id
        for item in evidence.get("review_replacements", [])
    ):
        raise ValidationError("Replacement reviewer must use a fresh native session")
    sessions[phase] = {
        **identity,
        "thread_id": thread_id,
        **session_snapshot,
    }


def _validate_reporting_correction_outputs(
    *,
    value: Mapping[str, Any],
    outputs: dict[str, Any],
    reporting_correction: Mapping[str, Any] | None,
) -> None:
    if reporting_correction is None:
        return
    fields_only_fn = resolve_seam(report_fields_only, "_report_fields_only", "report_fields_only")
    labels_only_fn = resolve_seam(report_labels_only, "_report_labels_only", "report_labels_only")
    if {key: item for key, item in value.items() if key != "outputs"} != reporting_correction[
        "envelope"
    ] or not (
        fields_only_fn(
            reporting_correction["outputs"],
            outputs,
            reporting_correction["diagnostics"]["paths"],
        )
        if reporting_correction["diagnostics"].get("kind") == "report_structure"
        else labels_only_fn(reporting_correction["outputs"], outputs)
    ):
        raise ValidationError("Reporting correction changed report content")


def _validate_archive_candidate(
    *,
    state: dict[str, Any],
    workflow_step: RunPlanStepOut | None,
    phase: str,
    decision: Any,
    outputs: Mapping[str, Any],
    evidence: dict[str, Any],
    candidate_required: bool,
    tracker: _ValidationTracker,
) -> bool:
    archive_dir_fn = resolve_seam(archive_directory, "_archive_directory", "archive_directory")
    outputs_fn = resolve_seam(result_outputs, "_result_outputs", "result_outputs")
    archive_cand_fn = resolve_seam(archive_candidate, "archive_candidate")
    archive_digest_fn = resolve_seam(archive_source_digest, "archive_source_digest")

    archive_contract = workflow_step is None and (
        evidence.get("candidate", {}).get("kind") == "archives"
        or (
            isinstance(outputs.get("candidate"), dict)
            and outputs["candidate"].get("kind") == "archives"
        )
    )
    if archive_contract and state.get("connection_id"):
        tracker.code = "candidate_validation"
        archive_dir_fn(state)
    invalid_candidate_field = (
        workflow_step is None
        and "candidate" in outputs
        and (
            not isinstance(outputs["candidate"], dict)
            or outputs["candidate"].get("kind") != "archives"
        )
    )
    if invalid_candidate_field or (archive_contract and "commit_sha" in outputs):
        # Output shape does not diagnose a changed deliverable or
        # authorize archive reconciliation. Preserve the raw report.
        evidence[phase]["validation_context"] = {
            "rule": "ordinary_candidate_report",
            "paths": ["$.candidate" if invalid_candidate_field else "$.commit_sha"],
            "operation": "tracker.startDelivery",
            "phase": phase,
            "expected_fields": {
                "git": ["commit_sha"],
                "archives": ["candidate"],
                "proof_only": [],
            },
        }
        raise ValidationError(
            "Invalid ordinary candidate report: Git uses outputs.commit_sha "
            "and omits outputs.candidate; archives use outputs.candidate "
            "with kind='archives' and omit outputs.commit_sha "
            "(prerequisite revisions use outputs.backend_commit_sha); "
            "proof-only work omits both. Do not echo the input candidate."
        )
    if archive_contract and decision in {"success", "repair", "blocked"}:
        tracker.code = "candidate_validation"
        prior_candidate = evidence.get("candidate", {})
        if prior_candidate.get("kind") != "archives" and (
            candidate_required
            or prior_candidate.get("commit_sha")
            or any(
                attempt.get("candidate", {}).get("commit_sha")
                or "commit_sha"
                in outputs_fn(
                    (attempt.get("delivery", {}).get("result") or {}).get("outputs", "{}")
                )
                for attempt in evidence.get("attempts", [])
            )
        ):
            raise ValidationError(
                "Enrolled Git candidate requires explicit candidate reconciliation"
            )
        returned_candidate = outputs.get("candidate")
        if not isinstance(returned_candidate, dict):
            raise ValidationError("Archive deliverable must return its candidate")
        current_candidate = archive_cand_fn(state["project_dir"], returned_candidate)
        if prior_candidate.get("kind") == "archives":
            if archive_layout(current_candidate) != archive_layout(prior_candidate):
                raise ValidationError("Archive candidate live scope changed")
            if phase == "review" and current_candidate != prior_candidate:
                raise ValidationError("Review archive candidate differs from delivery")
            if (
                phase == "delivery"
                and decision != "blocked"
                and evidence.get("repair_count", 0)
                and archive_digest_fn(state["project_dir"], current_candidate)
                == archive_digest_fn(state["project_dir"], prior_candidate)
            ):
                raise ValidationError("Archive source repair requires changed source bytes")
        if phase == "delivery":
            evidence["candidate"] = current_candidate
    return archive_contract


def _validate_git_candidate(
    *,
    state: dict[str, Any],
    workflow_step: RunPlanStepOut | None,
    phase: str,
    decision: Any,
    outputs: Mapping[str, Any],
    evidence: dict[str, Any],
    occurrence: dict[str, Any],
    brief: dict[str, Any],
    candidate_required: bool,
    archive_contract: bool,
    tracker: _ValidationTracker,
) -> None:
    git_fn = resolve_seam(run_git, "_git", "run_git")
    commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    evidence_only_fn = resolve_seam(
        evidence_only_candidate, "_evidence_only_candidate", "evidence_only_candidate"
    )

    returned_sha = outputs.get("commit_sha")
    changed_candidate = False
    if workflow_step is None:
        # Proof-only approval must not erase a prior source change
        # when a later correction has legacy/ambiguous intent.
        for attempt in evidence["attempts"]:
            prior = attempt.get("candidate", {})
            if (
                attempt.get("review", {}).get("validated_outcome") == "success"
                and prior.get("commit_sha")
                and prior.get("base_commit_sha")
                and prior["commit_sha"] != prior["base_commit_sha"]
            ):
                changed_candidate = True
                break
    # A blocked delivery can explicitly retain a finished commit;
    # unfinished dirty work keeps its separate ownership receipt.
    blocked_commit = (
        workflow_step is None
        and phase == "delivery"
        and decision == "blocked"
        and "commit_sha" in outputs
        and not state.get("connection_id")
        and not git_fn(
            state["project_dir"],
            "status",
            "--porcelain",
            "--untracked-files=all",
        )
    )
    if not (
        not archive_contract
        and (
            decision in {"success", "repair"}
            or blocked_commit
            or (workflow_step is None and phase == "review" and decision == "blocked")
        )
        and (
            "commit_sha" in outputs
            or candidate_required
            or evidence["candidate"].get("commit_sha")
            or changed_candidate
            or (
                workflow_step is None
                and any(
                    attempt.get("candidate", {}).get("commit_sha")
                    for attempt in evidence["attempts"]
                )
            )
        )
    ):
        return
    tracker.evidence_only = (
        workflow_step is None
        and not state.get("connection_id")
        and evidence_only_fn(occurrence, evidence, state["project_dir"], brief) is not None
    )
    intent = occurrence.get("correction_intent") or {}
    source_repair = (
        intent.get("work_intent") == "source_repair"
        and intent.get("target_attempt") == occurrence["attempt"]
    )
    tracker.code = "candidate_validation"
    if state.get("connection_id"):
        # The local runner validates clean HEAD and ancestry.
        if not isinstance(returned_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", returned_sha):
            raise ValidationError("Connected candidate requires an exact commit SHA")
        sha = returned_sha
    else:
        sha = commit_fn(
            state["project_dir"],
            returned_sha,
            evidence["candidate"].get("base_commit_sha"),
        )
    if tracker.evidence_only and sha != occurrence["correction_intent"]["candidate_commit_sha"]:
        raise ValidationError("Evidence-only work requires the unchanged admitted candidate")
    if workflow_step is not None or phase == "delivery":
        if (
            workflow_step is None
            and not tracker.evidence_only
            and (evidence.get("repair_count", 0) or changed_candidate or source_repair)
            and sha == evidence["candidate"].get("base_commit_sha")
        ):
            if not blocked_commit:
                raise ValidationError("Repair requires a new descendant commit")
            # An interrupted repair may report its unchanged
            # baseline without claiming a finished candidate.
        else:
            evidence["candidate"]["commit_sha"] = sha
    elif sha != evidence["candidate"].get("commit_sha"):
        raise ValidationError("Review commit_sha differs from the delivery candidate")


def evaluate_phase_result(
    *,
    result: AgentRunResult,
    state: dict[str, Any],
    ticket_key: str,
    workflow_step: RunPlanStepOut | None,
    phase: str,
    host_key: str,
    identity: dict[str, Any],
    session_snapshot: dict[str, Any],
    resume_thread_id: str | None,
    evidence: dict[str, Any],
    occurrence: dict[str, Any],
    brief: dict[str, Any],
    candidate_required: bool,
    baseline_clean: bool,
    reporting_correction: Mapping[str, Any] | None,
    reconciliation: str | None,
) -> EvaluatedPhaseOutcome:
    """Validate session identity, outputs, and candidates; capture owned dirty work if needed."""
    outputs_fn = resolve_seam(result_outputs, "_result_outputs", "result_outputs")
    owned_work_fn = resolve_seam(owned_work_receipt, "_owned_work_receipt", "owned_work_receipt")
    max_repair_passes = resolve_seam(MAX_REPAIR_PASSES, "MAX_REPAIR_PASSES")

    sessions = evidence.setdefault("sessions", {})
    value = result.result or {}
    decision = value.get("status")
    outputs: dict[str, Any] = {}
    validation_error: str | None = None
    tracker = _ValidationTracker()
    valid = result.ok

    if valid:
        try:
            _validate_native_session(
                result=result,
                phase=phase,
                host_key=host_key,
                identity=identity,
                session_snapshot=session_snapshot,
                resume_thread_id=resume_thread_id,
                evidence=evidence,
                sessions=sessions,
            )
            outputs = outputs_fn(value["outputs"])
            _validate_reporting_correction_outputs(
                value=value,
                outputs=outputs,
                reporting_correction=reporting_correction,
            )
            archive_contract = _validate_archive_candidate(
                state=state,
                workflow_step=workflow_step,
                phase=phase,
                decision=decision,
                outputs=outputs,
                evidence=evidence,
                candidate_required=candidate_required,
                tracker=tracker,
            )
            _validate_git_candidate(
                state=state,
                workflow_step=workflow_step,
                phase=phase,
                decision=decision,
                outputs=outputs,
                evidence=evidence,
                occurrence=occurrence,
                brief=brief,
                candidate_required=candidate_required,
                archive_contract=archive_contract,
                tracker=tracker,
            )
        except (ValidationError, OSError, ValueError) as error:
            validation_error = str(error)
            evidence[phase]["validation_error"] = validation_error
            valid = False
    # Error receipts can still identify the exact native session for explicit requeue.
    elif (
        sessions.get(phase) is None
        and result.thread_id
        and not any(
            item.get("session", {}).get("host_key") == host_key
            and item.get("session", {}).get("thread_id") == result.thread_id
            for item in evidence.get("review_replacements", [])
        )
    ):
        sessions[phase] = {
            **identity,
            "thread_id": result.thread_id,
            **session_snapshot,
        }

    if (
        phase == "delivery"
        and not (valid and decision in {"success", "repair"})
        and result.thread_id
        and {
            key: item
            for key, item in sessions.get("delivery", {}).items()
            if key != "agent_snapshot"
        }
        == {**identity, "thread_id": result.thread_id}
    ):
        owned = (
            None
            if state.get("connection_id")
            else owned_work_fn(
                state["project_dir"],
                ticket_key,
                evidence,
                baseline_clean=baseline_clean,
            )
        )
        if owned:
            evidence["owned_work"] = owned
        else:
            evidence.pop("owned_work", None)
    elif phase == "delivery" and valid and decision in {"success", "repair"}:
        evidence.pop("owned_work", None)

    if workflow_step is None and valid:
        evidence[phase]["validated_outcome"] = decision
    next_reconciliation = reconciliation
    if phase == "review":
        # Terminal results end this continuation even when blocked,
        # invalid or rejected. Only controller loss retains it.
        evidence.pop("review_replacement_active", None)
        evidence.pop("candidate_reconciliation_active", None)
        next_reconciliation = None

    repair = (
        valid
        and workflow_step is None
        and phase == "review"
        and decision == "repair"
        and evidence["repair_count"] < max_repair_passes
    )
    accepted = valid and decision == "success"
    return EvaluatedPhaseOutcome(
        valid=valid,
        accepted=accepted,
        repair=repair,
        decision=decision,
        value=value,
        outputs=outputs,
        validation_error=validation_error,
        validation_code=tracker.code,
        evidence_only=tracker.evidence_only,
        reconciliation=next_reconciliation,
    )


__all__ = [
    "EvaluatedPhaseOutcome",
    "evaluate_phase_result",
    "normalize_phase_result",
]
