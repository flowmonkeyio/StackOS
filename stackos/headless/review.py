"""Reviewer structured_output schema-repair fallback and deterministic arbiter (Phase 3).

Fixes the `MYB-325` Carbon High `"missing native structured_output"` flake without
weakening strict `P0`/`P1` blocking or single-reviewer fail-closed guarantees.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import ValidationError as PydanticValidationError

SeverityLevel = Literal["P0", "P1", "P2", "P3"]
VerdictKind = Literal["PASS", "BLOCK"]
ReviewerMode = Literal["single", "triad"]
ReviewerOutcomeKind = Literal["valid_verdict", "transport_or_schema_error"]
ArbiterDecisionKind = Literal["PASS", "BLOCK", "PARKED"]

REVIEW_VERDICT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "evidence"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "BLOCK"]},
        "tree": {"type": ["string", "null"], "pattern": "^(?:[0-9a-f]{40}|[0-9a-f]{64})$"},
        "evidence": {"type": "string", "minLength": 1, "pattern": r"\S"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "file", "line", "title"],
                "properties": {
                    "severity": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                    "file": {"type": "string", "minLength": 1, "pattern": r"\S"},
                    "line": {"type": "integer", "minimum": 1},
                    "title": {"type": "string", "minLength": 1, "pattern": r"\S"},
                    "detail": {"type": "string"},
                    "suggested_fix": {"type": ["string", "null"]},
                },
            },
        },
    },
}

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


class ReviewFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: SeverityLevel
    file: str = Field(min_length=1)
    line: int = Field(ge=1)
    title: str = Field(min_length=1)
    detail: str = ""
    suggested_fix: str | None = None

    @field_validator("file", "title")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be non-blank")
        return value.strip()

    @property
    def is_blocking_severity(self) -> bool:
        return self.severity in {"P0", "P1"}

    @property
    def has_file_line_evidence(self) -> bool:
        return bool(self.file.strip()) and self.line >= 1


class ReviewVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: VerdictKind
    tree: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    evidence: str = Field(min_length=1)
    findings: list[ReviewFinding] = Field(default_factory=list)


def _normalize_candidate_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Unwrap StackOS launcher or assessment envelopes into canonical ReviewVerdict shape."""
    candidate = dict(raw)
    # Unwrap task_delivery envelope carrying JSON-encoded `outputs`.
    if "outputs" in candidate and "verdict" not in candidate:
        raw_outputs = candidate["outputs"]
        parsed_outputs: Any = None
        if isinstance(raw_outputs, str):
            try:
                parsed_outputs = json.loads(raw_outputs)
            except ValueError:
                parsed_outputs = None
        elif isinstance(raw_outputs, dict):
            parsed_outputs = raw_outputs
        if isinstance(parsed_outputs, dict):
            if isinstance(parsed_outputs.get("assessment"), dict):
                candidate = dict(parsed_outputs["assessment"])
            elif "verdict" in parsed_outputs:
                candidate = dict(parsed_outputs)

    if isinstance(candidate.get("assessment"), dict) and "verdict" not in candidate:
        candidate = dict(candidate["assessment"])

    # Normalize camelCase suggestedFix -> suggested_fix on findings if present.
    if isinstance(candidate.get("findings"), list):
        norm_findings: list[Any] = []
        for item in candidate["findings"]:
            if isinstance(item, dict) and "suggestedFix" in item and "suggested_fix" not in item:
                copied = dict(item)
                copied["suggested_fix"] = copied.pop("suggestedFix")
                norm_findings.append(copied)
            else:
                norm_findings.append(item)
        candidate["findings"] = norm_findings
    return candidate


def validate_review_verdict_dict(
    payload: dict[str, Any],
    *,
    expected_tree: str | None = None,
    require_explicit_tree: bool = True,
) -> ReviewVerdict:
    normalized = _normalize_candidate_dict(payload)
    if normalized.get("tree") is None:
        normalized.pop("tree", None)
    schema_check = dict(normalized)
    jsonschema_validate(schema_check, REVIEW_VERDICT_JSON_SCHEMA)
    verdict = ReviewVerdict.model_validate(normalized)
    if not verdict.evidence.strip():
        raise ValueError("Review evidence must be non-blank")
    if verdict.verdict == "PASS" and any(f.is_blocking_severity for f in verdict.findings):
        raise ValueError("PASS verdict cannot contain P0/P1 blocking findings")
    if expected_tree is not None:
        if verdict.tree is not None and verdict.tree != expected_tree:
            raise ValueError(
                f"Reviewer verdict tree {verdict.tree} != candidate tree {expected_tree}"
            )
        if verdict.verdict == "PASS" and verdict.tree is None:
            if require_explicit_tree:
                raise ValueError(
                    "Reviewer PASS verdict is missing explicit candidate tree SHA binding"
                )
            verdict = verdict.model_copy(update={"tree": expected_tree})
    return verdict


def _extract_balanced_json_dicts(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    idx = 0
    length = len(text)
    while idx < length:
        brace = text.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, brace)
        except ValueError:
            idx = brace + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
            idx = end
        else:
            idx = brace + 1
    return found


def extract_strict_review_verdict(
    raw_text: str,
    *,
    expected_tree: str | None = None,
    require_explicit_tree: bool = True,
) -> ReviewVerdict:
    """Strictly extract and validate a single unambiguous ReviewVerdict JSON block from raw text."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Empty raw reviewer response")

    stripped = raw_text.strip()
    candidates: list[dict[str, Any]] = []
    seen_Payloads: set[str] = set()

    def _add_candidate(obj: dict[str, Any]) -> None:
        try:
            digest = json.dumps(obj, sort_keys=True)
        except TypeError:
            return
        if digest not in seen_Payloads:
            seen_Payloads.add(digest)
            candidates.append(obj)

    # 1. Exact whole-response JSON object.
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            whole = json.loads(stripped)
            if isinstance(whole, dict):
                return validate_review_verdict_dict(
                    whole,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
        except (ValueError, JsonSchemaValidationError, PydanticValidationError):
            pass

    # 2. Always collect both fenced ```json ... ``` blocks AND balanced JSON objects
    # so unrelated fenced examples cannot shadow the real verdict.
    for match in _FENCED_JSON_RE.finditer(raw_text):
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                _add_candidate(parsed)
        except ValueError:
            continue

    for balanced in _extract_balanced_json_dicts(raw_text):
        _add_candidate(balanced)

    valid_verdicts: list[ReviewVerdict] = []
    errors: list[str] = []
    for item in candidates:
        try:
            valid_verdicts.append(
                validate_review_verdict_dict(
                    item,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
            )
        except (ValueError, JsonSchemaValidationError, PydanticValidationError) as exc:
            errors.append(str(exc))

    if not valid_verdicts:
        detail = errors[0] if errors else "no JSON object found"
        raise ValueError(f"Could not extract valid ReviewVerdict from raw response: {detail}")

    # Fail closed if multiple extracted blocks disagree on verdict, tree, or findings.
    canonical_signatures = {
        (
            v.verdict,
            v.tree,
            tuple((f.severity, f.file, f.line, f.title) for f in v.findings),
        )
        for v in valid_verdicts
    }
    if len(canonical_signatures) > 1:
        raise ValueError("Ambiguous conflicting ReviewVerdict JSON blocks in raw response")
    return valid_verdicts[-1]


@dataclass(frozen=True)
class RawReviewerInvocation:
    structured_output: dict[str, Any] | None
    raw_text: str | None = None
    error: str | None = None
    exit_code: int = 0
    thread_id: str | None = None


@dataclass(frozen=True)
class ReviewerExecutionResult:
    reviewer_id: str
    outcome: ReviewerOutcomeKind
    verdict: ReviewVerdict | None
    attempts_used: int
    recovered_via_raw_json: bool = False
    error: str | None = None
    raw_artifact_paths: tuple[str, ...] = ()
    thread_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.verdict is not None:
            payload["verdict"] = self.verdict.model_dump(mode="json")
        return payload


def execute_reviewer_with_fallback(
    reviewer_id: str,
    invoke_fn: Callable[[int], RawReviewerInvocation],
    *,
    artifacts_dir: Path,
    expected_tree: str | None = None,
    require_explicit_tree: bool = True,
    max_retries: int = 1,
) -> ReviewerExecutionResult:
    """Run one reviewer role with native structured_output -> raw JSON schema repair -> 1 retry."""
    artifacts_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved_artifacts: list[str] = []
    last_error: str | None = None
    last_thread: str | None = None
    total_attempts = 1 + max(0, max_retries)

    for attempt_num in range(1, total_attempts + 1):
        call = invoke_fn(attempt_num)
        last_thread = call.thread_id or last_thread

        # 1. Try native structured_output first when present and exit_code == 0.
        if call.exit_code == 0 and isinstance(call.structured_output, dict):
            try:
                verdict = validate_review_verdict_dict(
                    call.structured_output,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
                return ReviewerExecutionResult(
                    reviewer_id=reviewer_id,
                    outcome="valid_verdict",
                    verdict=verdict,
                    attempts_used=attempt_num,
                    recovered_via_raw_json=False,
                    raw_artifact_paths=tuple(saved_artifacts),
                    thread_id=last_thread,
                )
            except (ValueError, JsonSchemaValidationError, PydanticValidationError) as exc:
                last_error = f"Native structured_output failed schema validation: {exc}"

        # 2. Schema-repair fallback on raw response text when native structured_output is missing.
        if call.exit_code == 0 and call.raw_text:
            try:
                verdict = extract_strict_review_verdict(
                    call.raw_text,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
                artifact = (
                    artifacts_dir / f"review-{reviewer_id}-attempt-{attempt_num}.recovered.txt"
                )
                artifact.write_text(call.raw_text, encoding="utf-8")
                saved_artifacts.append(str(artifact))
                return ReviewerExecutionResult(
                    reviewer_id=reviewer_id,
                    outcome="valid_verdict",
                    verdict=verdict,
                    attempts_used=attempt_num,
                    recovered_via_raw_json=True,
                    raw_artifact_paths=tuple(saved_artifacts),
                    thread_id=last_thread,
                )
            except ValueError as exc:
                last_error = f"{call.error or 'missing native structured_output'} ({exc})"
        else:
            last_error = last_error or call.error or f"Reviewer exited with code {call.exit_code}"

        # Persist malformed/missing raw artifact for audit before retry or parking.
        artifact_path = artifacts_dir / f"review-{reviewer_id}-attempt-{attempt_num}.raw.json"
        artifact_path.write_text(
            json.dumps(
                {
                    "reviewer_id": reviewer_id,
                    "attempt": attempt_num,
                    "exit_code": call.exit_code,
                    "error": call.error,
                    "validation_error": last_error,
                    "structured_output": call.structured_output,
                    "raw_text": call.raw_text,
                    "thread_id": call.thread_id,
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        saved_artifacts.append(str(artifact_path))

    return ReviewerExecutionResult(
        reviewer_id=reviewer_id,
        outcome="transport_or_schema_error",
        verdict=None,
        attempts_used=total_attempts,
        recovered_via_raw_json=False,
        error=last_error or "Reviewer failed structured_output and schema-repair fallback",
        raw_artifact_paths=tuple(saved_artifacts),
        thread_id=last_thread,
    )


@dataclass(frozen=True)
class ArbiterDecision:
    decision: ArbiterDecisionKind
    mode: ReviewerMode
    deterministic_gate_green: bool
    blocking_findings: tuple[ReviewFinding, ...] = ()
    degraded_quorum: bool = False
    degraded_quorum_receipt: dict[str, Any] | None = None
    park_status: str | None = None
    burn_builder_retry: bool = False
    next_action: Literal["publish", "builder_fix_loop", "needs_owner", "park_transport_blocked"] = (
        "publish"
    )
    reason: str = ""
    raw_artifact_paths: tuple[str, ...] = ()
    reviewer_results: tuple[ReviewerExecutionResult, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "mode": self.mode,
            "deterministic_gate_green": self.deterministic_gate_green,
            "blocking_findings": [f.model_dump(mode="json") for f in self.blocking_findings],
            "degraded_quorum": self.degraded_quorum,
            "degraded_quorum_receipt": self.degraded_quorum_receipt,
            "park_status": self.park_status,
            "burn_builder_retry": self.burn_builder_retry,
            "next_action": self.next_action,
            "reason": self.reason,
            "raw_artifact_paths": list(self.raw_artifact_paths),
            "reviewer_results": [r.to_dict() for r in self.reviewer_results],
        }


def arbitrate_reviews(
    results: list[ReviewerExecutionResult],
    *,
    mode: ReviewerMode,
    deterministic_gate_green: bool,
    fix_iteration: int = 0,
    max_fix_iterations: int = 2,
) -> ArbiterDecision:
    """Apply deterministic Phase 3 review quorum and P0/P1 blocking rules."""
    if not results:
        raise ValueError("arbitrate_reviews requires at least one reviewer result")

    all_artifacts: list[str] = []
    blocking_findings: list[ReviewFinding] = []
    explicit_blockers: list[str] = []
    clean_passes: list[ReviewerExecutionResult] = []
    transport_failures: list[ReviewerExecutionResult] = []

    for res in results:
        all_artifacts.extend(res.raw_artifact_paths)
        if res.outcome == "transport_or_schema_error" or res.verdict is None:
            transport_failures.append(res)
            continue
        reviewer_p0_p1 = [f for f in res.verdict.findings if f.is_blocking_severity]
        blocking_findings.extend(reviewer_p0_p1)
        if res.verdict.verdict == "BLOCK" or reviewer_p0_p1:
            explicit_blockers.append(res.reviewer_id)
        else:
            clean_passes.append(res)

    # Rule 1: Any valid P0/P1 finding (all validated with non-blank file and line >= 1)
    # or explicit BLOCK verdict -> BLOCK.
    if blocking_findings or explicit_blockers:
        can_fix = fix_iteration < max_fix_iterations
        return ArbiterDecision(
            decision="BLOCK",
            mode=mode,
            deterministic_gate_green=deterministic_gate_green,
            blocking_findings=tuple(blocking_findings),
            degraded_quorum=False,
            burn_builder_retry=can_fix,
            next_action="builder_fix_loop" if can_fix else "needs_owner",
            reason=(
                f"Blocked by reviewer findings ({len(blocking_findings)} P0/P1 finding(s) "
                f"from {', '.join(explicit_blockers)})."
            ),
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Rule 2: Deterministic proof gate must be green for any PASS.
    if not deterministic_gate_green:
        can_fix = fix_iteration < max_fix_iterations
        return ArbiterDecision(
            decision="BLOCK",
            mode=mode,
            deterministic_gate_green=False,
            burn_builder_retry=can_fix,
            next_action="builder_fix_loop" if can_fix else "needs_owner",
            reason="Deterministic proof gate failed; review quorum cannot pass.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Rule 3: Single-reviewer Carbon High mode — NEVER auto-pass on missing structured_output.
    if mode == "single":
        if len(results) != 1:
            raise ValueError("Single-reviewer mode expects exactly 1 reviewer result")
        sole = results[0]
        if sole.outcome == "transport_or_schema_error" or sole.verdict is None:
            return ArbiterDecision(
                decision="PARKED",
                mode="single",
                deterministic_gate_green=True,
                park_status="review_transport_blocked",
                burn_builder_retry=False,
                next_action="park_transport_blocked",
                reason=(
                    f"Single reviewer {sole.reviewer_id} failed structured_output and "
                    f"schema-repair after {sole.attempts_used} attempt(s): {sole.error}"
                ),
                raw_artifact_paths=tuple(all_artifacts),
                reviewer_results=tuple(results),
            )
        return ArbiterDecision(
            decision="PASS",
            mode="single",
            deterministic_gate_green=True,
            degraded_quorum=False,
            next_action="publish",
            reason=f"Single reviewer {sole.reviewer_id} returned clean PASS.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Rule 4: Multi-reviewer Triad mode (3 configured reviewers).
    if len(results) != 3:
        raise ValueError("Triad reviewer mode expects 3 configured reviewers")

    if len(clean_passes) == 3 and not transport_failures:
        return ArbiterDecision(
            decision="PASS",
            mode="triad",
            deterministic_gate_green=True,
            degraded_quorum=False,
            next_action="publish",
            reason="All 3 Triad reviewers returned clean PASS with 0 P0/P1 findings.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    if (
        len(clean_passes) == 2
        and len(transport_failures) == 1
        and transport_failures[0].outcome == "transport_or_schema_error"
        and transport_failures[0].attempts_used >= 2
    ):
        flaked = transport_failures[0]
        degraded_receipt = {
            "quorum": "2-of-3",
            "degraded": True,
            "passing_reviewers": [r.reviewer_id for r in clean_passes],
            "failed_reviewer": flaked.reviewer_id,
            "failure_classification": flaked.outcome,
            "attempts_used": flaked.attempts_used,
            "error": flaked.error,
            "raw_artifact_paths": list(flaked.raw_artifact_paths),
            "p0_p1_findings_count": 0,
            "deterministic_gate_green": True,
        }
        return ArbiterDecision(
            decision="PASS",
            mode="triad",
            deterministic_gate_green=True,
            degraded_quorum=True,
            degraded_quorum_receipt=degraded_receipt,
            next_action="publish",
            reason=(
                f"2-of-3 clean PASS quorum accepted ({clean_passes[0].reviewer_id}, "
                f"{clean_passes[1].reviewer_id}); {flaked.reviewer_id} failed strictly on "
                "transport_or_schema_error after retry."
            ),
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Fewer than 2 clean passes in Triad mode -> park without burning builder retries.
    return ArbiterDecision(
        decision="PARKED",
        mode="triad",
        deterministic_gate_green=True,
        park_status="review_transport_blocked",
        burn_builder_retry=False,
        next_action="park_transport_blocked",
        reason=(
            f"Insufficient Triad review quorum: {len(clean_passes)} clean PASS, "
            f"{len(transport_failures)} transport_or_schema_error."
        ),
        raw_artifact_paths=tuple(all_artifacts),
        reviewer_results=tuple(results),
    )
