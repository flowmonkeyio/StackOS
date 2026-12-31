"""Reviewer structured_output schema-repair fallback and deterministic arbiter (Phase 3).

Recovers missing native `structured_output` from authenticated terminal raw responses without
weakening strict `P0`/`P1` blocking or single-reviewer fail-closed guarantees.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import ValidationError as PydanticValidationError

from stackos.artifacts import redact_secret_text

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

STRICT_REVIEW_OUTPUT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "tree", "evidence", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "BLOCK"]},
        "tree": {"type": ["string", "null"]},
        "evidence": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "severity",
                    "file",
                    "line",
                    "title",
                    "detail",
                    "suggested_fix",
                ],
                "properties": {
                    "severity": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "suggested_fix": {"type": ["string", "null"]},
                },
            },
        },
    },
}

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_PROSE_BLOCK_SIGNAL_RE = re.compile(
    r"(?im)(?:^|\b)(?:verdict|disposition)\s*[:=]\s*\*{0,2}\s*BLOCK\b"
)
_BARE_TOKEN_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}"
    r"|lin_api_[A-Za-z0-9_]{16,}|sk-[A-Za-z0-9_-]{16,})\b"
)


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


def extract_candidate_bound_blocking_findings(
    payload: dict[str, Any], *, expected_tree: str | None = None
) -> list[ReviewFinding]:
    """Extract valid P0/P1 findings bound to `expected_tree` across malformed envelopes."""
    normalized = _normalize_candidate_dict(payload)
    cand_tree = normalized.get("tree")
    if (
        expected_tree is not None
        and isinstance(cand_tree, str)
        and cand_tree.strip()
        and cand_tree.strip() != expected_tree
    ):
        return []
    raw_findings = normalized.get("findings")
    if not isinstance(raw_findings, list):
        return []
    extracted: list[ReviewFinding] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            continue
        try:
            finding = ReviewFinding.model_validate(item)
        except PydanticValidationError:
            continue
        if finding.is_blocking_severity and finding.has_file_line_evidence:
            extracted.append(finding)
    return extracted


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


def _extract_balanced_json_dicts(text: str) -> list[tuple[dict[str, Any], int, int]]:
    decoder = json.JSONDecoder()
    found: list[tuple[dict[str, Any], int, int]] = []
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
            found.append((obj, brace, end))
            idx = end
        else:
            idx = brace + 1
    return found


def _is_verdict_bearing_candidate(obj: dict[str, Any]) -> bool:
    norm = _normalize_candidate_dict(obj)
    verdict_val = norm.get("verdict")
    if isinstance(verdict_val, str) and verdict_val.strip().upper() in {"PASS", "BLOCK"}:
        return True
    findings_val = norm.get("findings")
    return isinstance(findings_val, list) and len(findings_val) > 0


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
    spans: list[tuple[int, int]] = []
    seen_payloads: set[str] = set()

    def _add_candidate(obj: dict[str, Any], span: tuple[int, int] | None = None) -> None:
        try:
            digest = json.dumps(obj, sort_keys=True)
        except TypeError:
            return
        if digest not in seen_payloads:
            seen_payloads.add(digest)
            candidates.append(obj)
        if span is not None:
            spans.append(span)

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

    for match in _FENCED_JSON_RE.finditer(raw_text):
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                _add_candidate(parsed, match.span())
        except ValueError:
            continue

    for balanced, start_idx, end_idx in _extract_balanced_json_dicts(raw_text):
        _add_candidate(balanced, (start_idx, end_idx))

    # F11: Reject multiple PASS/BLOCK verdict-bearing JSON objects.
    verdict_bearing = [c for c in candidates if _is_verdict_bearing_candidate(c)]
    if len(verdict_bearing) > 1:
        raise ValueError(
            "Ambiguous raw reviewer output: multiple PASS/BLOCK verdict-bearing JSON objects found"
        )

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
        raise ValueError(f"Unable to recover valid ReviewVerdict JSON ({detail})")
    if len(valid_verdicts) > 1:
        raise ValueError(
            "Ambiguous raw reviewer output: multiple distinct ReviewVerdict JSON objects found"
        )

    chosen = valid_verdicts[0]
    if chosen.verdict == "PASS":
        # Strip JSON spans and reject contradictory prose `Verdict: BLOCK` signals (F11).
        prose = raw_text
        for start_idx, end_idx in sorted(spans, reverse=True):
            prose = prose[:start_idx] + " " + prose[end_idx:]
        if _PROSE_BLOCK_SIGNAL_RE.search(prose):
            raise ValueError(
                "Contradictory raw reviewer output: prose signals BLOCK alongside JSON PASS"
            )
    return chosen


@dataclass(frozen=True)
class RawReviewerInvocation:
    structured_output: dict[str, Any] | None = None
    raw_text: str | None = None
    error: str | None = None
    exit_code: int = 0
    thread_id: str | None = None
    authenticated_terminal: bool = True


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
    observed_blocking_findings: tuple[ReviewFinding, ...] = ()
    genuine_unavailable: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["verdict"] = self.verdict.model_dump(mode="json") if self.verdict else None
        payload["observed_blocking_findings"] = [
            f.model_dump(mode="json") for f in self.observed_blocking_findings
        ]
        payload["raw_artifact_paths"] = list(self.raw_artifact_paths)
        return payload


def _dedup_findings(items: list[ReviewFinding]) -> list[ReviewFinding]:
    seen: set[tuple[str, str, int, str]] = set()
    out: list[ReviewFinding] = []
    for f in items:
        key = (f.severity, f.file, f.line, f.title)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def _redact_reviewer_text(text: str) -> str:
    from stackos.host_mcp.discovery import CONTROLLER_SECRET_ENV_KEYS

    cleaned = _BARE_TOKEN_RE.sub("[REDACTED]", redact_secret_text(text))
    for env_key in CONTROLLER_SECRET_ENV_KEYS:
        secret_val = os.getenv(env_key, "").strip()
        if len(secret_val) >= 8 and secret_val in cleaned:
            cleaned = cleaned.replace(secret_val, "[REDACTED]")
    return cleaned


def _redact_json_value(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_reviewer_text(value)
    if isinstance(value, dict):
        return {str(k): _redact_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_json_value(item) for item in value]
    return value


def _write_private_artifact(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    with suppress(OSError):
        os.chmod(path, 0o600)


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
    accumulated_blocking: list[ReviewFinding] = []
    saw_explicit_block_signal = False
    last_error: str | None = None
    last_thread: str | None = None
    total_attempts = 1 + max(0, max_retries)

    for attempt_num in range(1, total_attempts + 1):
        call = invoke_fn(attempt_num)
        last_thread = call.thread_id or last_thread
        attempt_blocking: list[ReviewFinding] = []

        if isinstance(call.structured_output, dict):
            attempt_blocking.extend(
                extract_candidate_bound_blocking_findings(
                    call.structured_output, expected_tree=expected_tree
                )
            )
            norm_so = _normalize_candidate_dict(call.structured_output)
            if str(norm_so.get("verdict") or "").strip().upper() == "BLOCK":
                saw_explicit_block_signal = True

        if call.exit_code == 0 and call.authenticated_terminal and call.raw_text:
            for cand_dict, _, _ in _extract_balanced_json_dicts(call.raw_text):
                attempt_blocking.extend(
                    extract_candidate_bound_blocking_findings(
                        cand_dict, expected_tree=expected_tree
                    )
                )
                norm_cand = _normalize_candidate_dict(cand_dict)
                if str(norm_cand.get("verdict") or "").strip().upper() == "BLOCK":
                    saw_explicit_block_signal = True
            if _PROSE_BLOCK_SIGNAL_RE.search(call.raw_text):
                saw_explicit_block_signal = True

        if attempt_blocking:
            accumulated_blocking = _dedup_findings([*accumulated_blocking, *attempt_blocking])

        # 1. Try native structured_output first when present and exit_code == 0.
        if call.exit_code == 0 and isinstance(call.structured_output, dict):
            try:
                verdict = validate_review_verdict_dict(
                    call.structured_output,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
                if accumulated_blocking and verdict.verdict == "PASS":
                    verdict = ReviewVerdict(
                        verdict="BLOCK",
                        tree=expected_tree or verdict.tree,
                        evidence="Forced BLOCK from preserved P0/P1 blocking finding(s).",
                        findings=accumulated_blocking,
                    )
                return ReviewerExecutionResult(
                    reviewer_id=reviewer_id,
                    outcome="valid_verdict",
                    verdict=verdict,
                    attempts_used=attempt_num,
                    recovered_via_raw_json=False,
                    raw_artifact_paths=tuple(saved_artifacts),
                    thread_id=last_thread,
                    observed_blocking_findings=tuple(accumulated_blocking),
                )
            except (ValueError, JsonSchemaValidationError, PydanticValidationError) as exc:
                last_error = f"Native structured_output failed schema validation: {exc}"

        # 2. Schema-repair fallback on authenticated terminal raw response text.
        if call.exit_code == 0 and call.authenticated_terminal and call.raw_text:
            try:
                verdict = extract_strict_review_verdict(
                    call.raw_text,
                    expected_tree=expected_tree,
                    require_explicit_tree=require_explicit_tree,
                )
                artifact = (
                    artifacts_dir / f"review-{reviewer_id}-attempt-{attempt_num}.recovered.txt"
                )
                _write_private_artifact(artifact, _redact_reviewer_text(call.raw_text))
                saved_artifacts.append(str(artifact))
                if accumulated_blocking and verdict.verdict == "PASS":
                    verdict = ReviewVerdict(
                        verdict="BLOCK",
                        tree=expected_tree or verdict.tree,
                        evidence="Forced BLOCK from preserved P0/P1 blocking finding(s).",
                        findings=accumulated_blocking,
                    )
                return ReviewerExecutionResult(
                    reviewer_id=reviewer_id,
                    outcome="valid_verdict",
                    verdict=verdict,
                    attempts_used=attempt_num,
                    recovered_via_raw_json=True,
                    raw_artifact_paths=tuple(saved_artifacts),
                    thread_id=last_thread,
                    observed_blocking_findings=tuple(accumulated_blocking),
                )
            except ValueError as exc:
                last_error = f"{call.error or 'missing native structured_output'} ({exc})"
        else:
            last_error = last_error or call.error or f"Reviewer exited with code {call.exit_code}"

        # Persist secret-redacted malformed/missing raw artifact for audit (F15).
        artifact_path = artifacts_dir / f"review-{reviewer_id}-attempt-{attempt_num}.raw.json"
        _write_private_artifact(
            artifact_path,
            json.dumps(
                _redact_json_value(
                    {
                        "reviewer_id": reviewer_id,
                        "attempt": attempt_num,
                        "exit_code": call.exit_code,
                        "authenticated_terminal": call.authenticated_terminal,
                        "error": call.error,
                        "validation_error": last_error,
                        "structured_output": call.structured_output,
                        "raw_text": call.raw_text,
                        "thread_id": call.thread_id,
                    }
                ),
                indent=2,
                sort_keys=True,
            ),
        )
        saved_artifacts.append(str(artifact_path))

        # F03: Never downgrade candidate-bound P0/P1 findings into retry/transport failure!
        if accumulated_blocking:
            synthesized = ReviewVerdict(
                verdict="BLOCK",
                tree=expected_tree,
                evidence=(
                    f"Forced BLOCK: preserved {len(accumulated_blocking)} candidate-bound "
                    "P0/P1 finding(s) from contradictory or malformed reviewer response."
                ),
                findings=accumulated_blocking,
            )
            return ReviewerExecutionResult(
                reviewer_id=reviewer_id,
                outcome="valid_verdict",
                verdict=synthesized,
                attempts_used=attempt_num,
                recovered_via_raw_json=False,
                error=_redact_reviewer_text(last_error) if last_error else None,
                raw_artifact_paths=tuple(saved_artifacts),
                thread_id=last_thread,
                observed_blocking_findings=tuple(accumulated_blocking),
            )

    safe_final_err = (
        _redact_reviewer_text(last_error)
        if last_error
        else "Reviewer failed structured_output and schema-repair fallback"
    )
    return ReviewerExecutionResult(
        reviewer_id=reviewer_id,
        outcome="transport_or_schema_error",
        verdict=None,
        attempts_used=total_attempts,
        recovered_via_raw_json=False,
        error=safe_final_err,
        raw_artifact_paths=tuple(saved_artifacts),
        thread_id=last_thread,
        observed_blocking_findings=tuple(accumulated_blocking),
        genuine_unavailable=not (accumulated_blocking or saw_explicit_block_signal),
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
    mode: ReviewerMode | None = None,
    expected_reviewers: int | None = None,
    deterministic_gate_green: bool = True,
    fix_iteration: int = 0,
    max_fix_iterations: int = 2,
) -> ArbiterDecision:
    """Apply model-agnostic review quorum and unconditional P0/P1 blocking rules."""
    if not results:
        raise ValueError("arbitrate_reviews requires at least one reviewer result")

    if expected_reviewers is not None:
        if expected_reviewers not in {1, 3}:
            raise ValueError(
                f"arbitrate_reviews supports 1 or 3 resolved reviewers, got {expected_reviewers}"
            )
        if mode == "single" and expected_reviewers != 1:
            raise ValueError("Single-reviewer mode requires expected_reviewers == 1")
        if mode == "triad" and expected_reviewers != 3:
            raise ValueError("Triad review mode requires expected_reviewers == 3")
        roster_count = expected_reviewers
    elif mode is not None:
        roster_count = 1 if mode == "single" else 3
    elif len(results) in {1, 3}:
        roster_count = len(results)
    else:
        raise ValueError(
            "arbitrate_reviews supports 1 (single) or 3 (triad) reviewer results, "
            f"got {len(results)}"
        )
    effective_mode: ReviewerMode = "single" if roster_count == 1 else "triad"

    all_artifacts: list[str] = []
    blocking_findings: list[ReviewFinding] = []
    explicit_blockers: list[str] = []
    clean_passes: list[ReviewerExecutionResult] = []
    transport_failures: list[ReviewerExecutionResult] = []

    for res in results:
        all_artifacts.extend(res.raw_artifact_paths)
        if res.observed_blocking_findings:
            blocking_findings.extend(res.observed_blocking_findings)
            if res.reviewer_id not in explicit_blockers:
                explicit_blockers.append(res.reviewer_id)
        if res.outcome == "transport_or_schema_error" or res.verdict is None:
            transport_failures.append(res)
            continue
        reviewer_p0_p1 = [f for f in res.verdict.findings if f.is_blocking_severity]
        blocking_findings.extend(reviewer_p0_p1)
        if res.verdict.verdict == "BLOCK" or reviewer_p0_p1:
            if res.reviewer_id not in explicit_blockers:
                explicit_blockers.append(res.reviewer_id)
        else:
            clean_passes.append(res)

    dedup_blocking = tuple(_dedup_findings(blocking_findings))

    # Rule 1: Any valid P0/P1 finding or explicit BLOCK verdict -> BLOCK unconditionally.
    if dedup_blocking or explicit_blockers:
        can_fix = fix_iteration < max_fix_iterations
        return ArbiterDecision(
            decision="BLOCK",
            mode=effective_mode,
            deterministic_gate_green=deterministic_gate_green,
            blocking_findings=dedup_blocking,
            degraded_quorum=False,
            burn_builder_retry=can_fix,
            next_action="builder_fix_loop" if can_fix else "needs_owner",
            reason=(
                f"Blocked by reviewer findings ({len(dedup_blocking)} P0/P1 finding(s) "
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
            mode=effective_mode,
            deterministic_gate_green=False,
            burn_builder_retry=can_fix,
            next_action="builder_fix_loop" if can_fix else "needs_owner",
            reason="Deterministic proof gate failed; review quorum cannot pass.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Rule 3: Single-reviewer roster - NEVER auto-pass on missing structured_output.
    if roster_count == 1:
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
            reason=f"Single reviewer {sole.reviewer_id} approved candidate.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    # Rule 4: 3-reviewer roster - 3-of-3 PASS, or 2-of-3 degraded quorum strictly when the sole
    # missing review is genuinely unavailable (zero blocking/contradictory BLOCK signals).
    if len(results) != 3:
        raise ValueError(f"Triad mode expects 3 reviewer results, got {len(results)}")

    if len(clean_passes) == 3:
        return ArbiterDecision(
            decision="PASS",
            mode="triad",
            deterministic_gate_green=True,
            degraded_quorum=False,
            next_action="publish",
            reason="Triad 3-of-3 reviewers approved candidate.",
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    if (
        len(clean_passes) == 2
        and len(transport_failures) == 1
        and transport_failures[0].genuine_unavailable
    ):
        failed = transport_failures[0]
        receipt = {
            "quorum": "2-of-3",
            "approved_reviewers": [r.reviewer_id for r in clean_passes],
            "failed_reviewer": failed.reviewer_id,
            "failed_attempts": failed.attempts_used,
            "failure_reason": failed.error,
            "raw_artifact_paths": list(failed.raw_artifact_paths),
        }
        return ArbiterDecision(
            decision="PASS",
            mode="triad",
            deterministic_gate_green=True,
            degraded_quorum=True,
            degraded_quorum_receipt=receipt,
            next_action="publish",
            reason=(
                f"Triad 2-of-3 degraded quorum approved candidate ({failed.reviewer_id} "
                f"genuinely unavailable after {failed.attempts_used} attempts)."
            ),
            raw_artifact_paths=tuple(all_artifacts),
            reviewer_results=tuple(results),
        )

    failed_ids = ", ".join(r.reviewer_id for r in transport_failures)
    return ArbiterDecision(
        decision="PARKED",
        mode="triad",
        deterministic_gate_green=True,
        park_status="review_transport_blocked",
        burn_builder_retry=False,
        next_action="park_transport_blocked",
        reason=(
            f"Triad review quorum unavailable ({len(clean_passes)} clean PASS, "
            f"non-eligible/failed reviewers: {failed_ids})."
        ),
        raw_artifact_paths=tuple(all_artifacts),
        reviewer_results=tuple(results),
    )
