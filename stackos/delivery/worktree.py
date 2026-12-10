"""Git/archive candidate worktree checks, cleanliness fingerprints, and directory guards."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from stackos.db.models import TrackerTask
from stackos.delivery._seam import facade_module, resolve_seam
from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.repositories.base import ValidationError
from stackos.task_candidates import archive_candidate


def _git_runner() -> Callable[..., str]:
    return resolve_seam(run_git, "_git", "run_git")


def run_git(project_dir: str, *args: str, strip: bool = True) -> str:
    """Run one ``git -C project_dir ...`` command and raise ``ValidationError`` on failure."""
    process = subprocess.run(
        ["git", "-C", project_dir, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode:
        reason = process.stderr.strip() or f"{args[0]} exited with status {process.returncode}"
        raise ValidationError(f"Git candidate check failed: {reason}")
    return process.stdout.strip() if strip else process.stdout


def committed_head(project_dir: str) -> str:
    """Return HEAD commit SHA after verifying the working tree is clean."""
    git = _git_runner()
    head = git(project_dir, "rev-parse", "--verify", "HEAD^{commit}")
    if git(project_dir, "status", "--porcelain", "--untracked-files=all"):
        raise ValidationError(
            "Delivery requires a clean committed candidate; working tree is dirty"
        )
    return head


def candidate_commit(project_dir: str, returned_sha: Any, base_sha: str | None) -> str:
    """Verify ``returned_sha`` matches clean HEAD and descends from ``base_sha`` if given."""
    git = _git_runner()
    if not isinstance(returned_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", returned_sha):
        raise ValidationError("Agent must return a real commit_sha")
    commit_sha = git(project_dir, "rev-parse", "--verify", f"{returned_sha}^{{commit}}")
    head_fn = resolve_seam(committed_head, "_committed_head", "committed_head")
    if commit_sha != head_fn(project_dir):
        raise ValidationError("Agent commit_sha does not match the current committed candidate")
    if base_sha:
        git(project_dir, "merge-base", "--is-ancestor", base_sha, commit_sha)
    return commit_sha


def baseline(project_dir: str) -> dict[str, str]:
    """Return ``{'base_commit_sha': HEAD}`` for a committed Git repo, or ``{}`` otherwise."""
    git = _git_runner()
    directory = Path(project_dir)
    if any((parent / ".git").exists() for parent in (directory, *directory.parents)):
        status = git(project_dir, "status", "--porcelain=v2", "--branch", "--untracked-files=no")
        if "# branch.oid (initial)" in status.splitlines():
            return {}  # A valid unborn branch has no optional commit identity yet.
        return {"base_commit_sha": git(project_dir, "rev-parse", "--verify", "HEAD^{commit}")}
    return {}


def worktree_snapshot(project_dir: str) -> dict[str, Any]:
    """Fingerprint staged, unstaged and untracked work without storing contents."""
    git = _git_runner()
    root = Path(git(project_dir, "rev-parse", "--show-toplevel"))
    paths: set[str] = set()
    snapshot: dict[str, Any] = {
        "version": 1,
        "head_commit_sha": git(project_dir, "rev-parse", "HEAD"),
    }
    for label, args in (("staged", ("--cached",)), ("unstaged", ())):
        diff = git(
            str(root), "diff", "--binary", "--no-ext-diff", "--no-textconv", *args, strip=False
        )
        snapshot[label] = sha256(diff.encode()).hexdigest()
        paths.update(
            filter(
                None, git(str(root), "diff", "--name-only", "-z", *args, strip=False).split("\0")
            )
        )
    untracked_entries: list[dict[str, Any]] = []
    for name in filter(
        None,
        git(str(root), "ls-files", "--others", "--exclude-standard", "-z", strip=False).split("\0"),
    ):
        path = root / name
        contents = str(path.readlink()).encode() if path.is_symlink() else path.read_bytes()
        untracked_entries.append(
            {
                "path_digest": sha256(name.encode()).hexdigest(),
                "sha256": sha256(contents).hexdigest(),
                "mode": path.lstat().st_mode,
            }
        )
        paths.add(name)
    untracked_entries.sort(key=lambda item: str(item["path_digest"]))
    snapshot["untracked"] = untracked_entries
    snapshot["path_digests"] = sorted(sha256(name.encode()).hexdigest() for name in paths)
    # Human-readable diagnostics undergo normal text redaction, never identity comparison.
    snapshot["paths"] = sorted(paths)
    return snapshot


def snapshot_integrity(snapshot: Any) -> dict[str, Any]:
    """Read v1 or intact legacy integrity fields without rewriting stored history."""
    error = "Invalid owned dirty work fingerprint; explicit reviewed adoption required"
    fields = {"head_commit_sha", "staged", "unstaged", "untracked", "paths"}
    if not isinstance(snapshot, dict):
        raise ValidationError(error)
    legacy = "version" not in snapshot
    if set(snapshot) != (fields if legacy else fields | {"version", "path_digests"}):
        raise ValidationError(error)
    if not legacy and (type(snapshot["version"]) is not int or snapshot["version"] != 1):
        raise ValidationError(error)
    paths = snapshot["paths"]
    if not isinstance(paths, list) or any(not isinstance(name, str) for name in paths):
        raise ValidationError(error)
    normalized: dict[str, Any] = {key: value for key, value in snapshot.items() if key != "paths"}
    if legacy:
        untracked = snapshot["untracked"]
        if (
            not isinstance(untracked, dict)
            or paths != sorted(set(paths))
            or any(
                not isinstance(name, str)
                or "[redacted" in name.lower()
                or name.startswith("/")
                or any(part in {"", ".", ".."} for part in name.split("/"))
                for name in [*paths, *untracked]
            )
            or not set(untracked).issubset(paths)
            or any(
                not isinstance(item, dict) or set(item) != {"sha256", "mode"}
                for item in untracked.values()
            )
        ):
            raise ValidationError(error)
        normalized.update(
            version=1,
            path_digests=sorted(sha256(name.encode()).hexdigest() for name in paths),
            untracked=sorted(
                (
                    {"path_digest": sha256(name.encode()).hexdigest(), **item}
                    for name, item in untracked.items()
                ),
                key=lambda item: str(item["path_digest"]),
            ),
        )

    def digest(value: Any, length: int = 64) -> bool:
        return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{length}}}", value) is not None

    if (
        not (digest(normalized["head_commit_sha"], 40) or digest(normalized["head_commit_sha"]))
        or not all(digest(normalized[key]) for key in ("staged", "unstaged"))
        or not isinstance(normalized["path_digests"], list)
        or not all(digest(value) for value in normalized["path_digests"])
        or normalized["path_digests"] != sorted(set(normalized["path_digests"]))
        or not isinstance(normalized["untracked"], list)
    ):
        raise ValidationError(error)
    names: list[str] = []
    for item in normalized["untracked"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"path_digest", "sha256", "mode"}
            or not digest(item["path_digest"])
            or not digest(item["sha256"])
            or type(item["mode"]) is not int
            or item["mode"] <= 0
            or item["path_digest"] not in normalized["path_digests"]
        ):
            raise ValidationError(error)
        names.append(item["path_digest"])
    if names != sorted(set(names)):
        raise ValidationError(error)
    return normalized


def recovery_review_present(review: Any) -> bool:
    """Return True when operator recovery carries a non-empty actor and reason."""
    return isinstance(review, dict) and all(
        isinstance(review.get(key), str) and bool(review[key].strip())
        for key in ("actor", "reason")
    )


def owned_work_receipt(
    project_dir: str,
    ticket_key: str,
    evidence: dict[str, Any],
    *,
    baseline_clean: bool = False,
    operator_recovery: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Capture a returned delivery, or an explicitly reviewed legacy recovery."""
    review_present = resolve_seam(
        recovery_review_present, "_recovery_review_present", "recovery_review_present"
    )
    if operator_recovery is not None and not review_present(operator_recovery):
        raise ValidationError("Owned dirty work adoption requires a review actor and reason")
    if not (baseline_clean or evidence.get("owned_work") or operator_recovery):
        return None  # Pre-existing dirt is never implicitly ticket-owned.
    base = evidence.get("candidate", {}).get("base_commit_sha")
    native_session = evidence.get("sessions", {}).get("delivery")
    if not base or not native_session or not native_session.get("thread_id"):
        return None
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    snapshot = snapshot_fn(project_dir)
    if not snapshot["paths"]:
        return None
    return {
        "ticket_key": ticket_key,
        "base_commit_sha": base,
        "session": deepcopy(native_session),
        "snapshot": snapshot,
        "source": "operator_recovery" if operator_recovery else "delivery_return",
        "captured_at": datetime.now(UTC).isoformat(),
        **({"operator_recovery": deepcopy(operator_recovery)} if operator_recovery else {}),
    }


def launch_baseline(
    project_dir: str,
    ticket_key: str,
    evidence: dict[str, Any],
    phase: str,
    native_session: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate and return the launch candidate baseline for a delivery or review attempt."""
    if evidence.get("candidate", {}).get("kind") == "archives":
        candidate = evidence["candidate"]
        if phase == "review":
            resolve_seam(archive_candidate, "archive_candidate")(project_dir, candidate)
        return deepcopy(candidate)
    review_present = resolve_seam(
        recovery_review_present, "_recovery_review_present", "recovery_review_present"
    )
    integrity_fn = resolve_seam(snapshot_integrity, "_snapshot_integrity", "snapshot_integrity")
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    receipt = evidence.get("owned_work")
    if "owned_work" in evidence:
        fields = {"ticket_key", "base_commit_sha", "session", "snapshot", "source", "captured_at"}
        base = receipt.get("base_commit_sha") if isinstance(receipt, dict) else None
        if not (
            isinstance(receipt, dict)
            and set(receipt)
            == fields
            | ({"operator_recovery"} if receipt.get("source") == "operator_recovery" else set())
            and phase == "delivery"
            and isinstance(native_session, dict)
            and native_session.get("thread_id")
            and receipt.get("ticket_key") == ticket_key
            and receipt.get("session") == native_session
            and isinstance(receipt.get("source"), str)
            and isinstance(receipt.get("captured_at"), str)
            and bool(receipt["captured_at"].strip())
            and (
                receipt.get("source") != "operator_recovery"
                or review_present(receipt.get("operator_recovery"))
            )
            and isinstance(base, str)
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", base)
            and base == evidence.get("candidate", {}).get("base_commit_sha")
            and receipt.get("source")
            in {
                "delivery_return",
                "operator_recovery",
                "upgrade_checkpoint",
                "runtime_continuation",
            }
            and integrity_fn(receipt.get("snapshot")) == integrity_fn(snapshot_fn(project_dir))
        ):
            raise ValidationError("Owned dirty work identity or snapshot mismatch; cannot resume")
        return {"base_commit_sha": receipt["base_commit_sha"]}
    candidate = evidence.get("candidate", {})
    if candidate.get("commit_sha"):
        resolve_seam(committed_head, "_committed_head", "committed_head")(project_dir)
    return resolve_seam(baseline, "_baseline", "baseline")(project_dir)


def same_directory(left: Path, right: Path) -> bool:
    """Compare two filesystem paths using both lexical equality and inode identity."""
    return left == right or (left.exists() and right.exists() and left.samefile(right))


def retain_directory(state: dict[str, Any], directory: Path) -> None:
    """Ensure task delivery retains its previously accepted working directory."""
    same_dir = resolve_seam(same_directory, "_same_directory", "same_directory")
    previous = state.get("project_dir")
    if previous and not same_dir(Path(previous).expanduser().resolve(), directory):
        raise ValidationError("Task delivery must retain its accepted working directory")


def retain_mcp_config(state: dict[str, Any], reference: dict[str, str] | None) -> None:
    """Ensure task delivery retains its previously accepted MCP configuration reference."""
    if state.get("project_dir") and state.get("mcp_config_ref") != reference:
        raise ValidationError("Task delivery must retain its accepted MCP configuration identity")


def archive_directory(state: dict[str, Any]) -> str:
    """Archive inventories are supported only by the local filesystem owner."""
    if state.get("connection_id"):
        raise ValidationError("Archive candidates are not supported for connected computers")
    return str(state["project_dir"])


def require_delivery_directory(
    session: Session, task: TrackerTask, directory: Path, admission_id: str
) -> None:
    """Shared directory exclusion for ordinary and checkpoint admission."""
    active_directories = session.exec(
        select(col(TrackerTask.metadata_json)["delivery"]["project_dir"].as_string()).where(
            TrackerTask.id != task.id,
            or_(
                col(TrackerTask.metadata_json)["delivery"]["status"]
                .as_string()
                .in_(("queued", "running")),
                and_(
                    col(TrackerTask.metadata_json)["delivery"]["slot_reserved"]
                    .as_boolean()
                    .is_(True),
                    or_(
                        col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                        == admission_id,
                        col(TrackerTask.metadata_json)["delivery"]["continuation_intent"][
                            "status"
                        ].as_string()
                        == "held",
                    ),
                ),
            ),
        )
    ).all()
    from stackos.project_setup_execution import setup_directories

    all_directories = [*active_directories, *setup_directories(session)]
    same_dir = resolve_seam(same_directory, "_same_directory", "same_directory")
    if any(
        path and same_dir(directory, Path(path).expanduser().resolve()) for path in all_directories
    ):
        raise ValidationError(
            "The working directory is already owned by an active task",
            data={"project_dir": str(directory), "next_operations": ["tracker.get"]},
        )


def evidence_only_candidate(
    occurrence: dict[str, Any],
    evidence: dict[str, Any],
    project_dir: str | None,
    brief: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Validate an explicit evidence-only candidate continuation against retained history."""
    git = _git_runner()
    td = facade_module()
    result_outputs = resolve_seam(td._result_outputs, "_result_outputs", "result_outputs")
    candidate_commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    process_control_cls = resolve_seam(ManagedProcessControl, "ManagedProcessControl")
    intent = occurrence.get("correction_intent")
    if (
        not intent
        or intent["work_intent"] != "evidence_only"
        or intent["target_attempt"] != occurrence["attempt"]
    ):
        return None
    if project_dir is None:
        raise ValidationError("Evidence-only continuation is not supported for connected computers")
    # A prelaunch refusal has no native receipt to archive. Never search past
    # the latest real attempt, which may have superseded earlier blocked work.
    prior_attempt = evidence["attempts"][-1] if evidence["attempts"] else {}
    prior = prior_attempt.get("candidate", {})
    delivery = prior_attempt.get("delivery", {})
    # A successful unchanged delivery can be rejected before commit_sha is
    # persisted when its assignment incorrectly required source repair. Explicit
    # proof-only admission may recover that SHA, never accept the old result.
    descendant_rejection = (
        delivery.get("validated_outcome") is None
        and delivery.get("validation_error") == "Repair requires a new descendant commit"
        and (delivery.get("result") or {}).get("status") == "success"
    )
    if delivery.get("validated_outcome") == "blocked" or descendant_rejection:
        mismatch = (
            "Evidence-only intent does not match retained descendant-rejected delivery"
            if descendant_rejection
            else "Evidence-only intent does not match retained blocked delivery"
        )
        native = evidence.get("sessions", {}).get("delivery", {})
        launch = delivery.get("launch", {})
        original = delivery.get("occurrence", {})
        result = delivery.get("result") or {}
        base = prior.get("base_commit_sha")
        sha = intent["candidate_commit_sha"]
        original_intent = original.get("correction_intent") or {}
        if not (
            delivery.get("selected_role") == "delivery_agent"
            and delivery.get("exit_code") == 0
            and delivery.get("error") is None
            and (descendant_rejection or delivery.get("validation_error") is None)
            and result.get("status") == ("success" if descendant_rejection else "blocked")
            and "review" not in prior_attempt
            and native.get("thread_id")
            and delivery.get("thread_id") == native["thread_id"]
            and delivery.get("agent") == native.get("agent")
            and {k: v for k, v in native.items() if k not in {"thread_id", "agent_snapshot"}}
            == {
                k: v
                for k, v in launch.items()
                if k not in {"sandbox", "started_at", "resume_thread_id"}
            }
            and launch.get("started_at")
            and original.get("attempt") == prior_attempt.get("attempt")
            and type(original.get("attempt")) is int
            and 0 < original["attempt"] < occurrence["attempt"]
            and original.get("resume_thread_id") == launch.get("resume_thread_id")
            and launch.get("resume_thread_id") in {None, native["thread_id"]}
            and original.get("launched_source")
            == {k: native[k] for k in ("source_ref", "source_digest") if k in native}
            and isinstance(base, str)
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", base)
            and original.get("candidate", {}).get("base_commit_sha") == base
            and prior.get("commit_sha", sha) == sha
            and occurrence["candidate"].get("base_commit_sha") in {sha, base}
            and (not descendant_rejection or sha == base)
            and not (
                not descendant_rejection
                and sha == base
                and (
                    prior_attempt.get("repair_count", 0)
                    or (
                        original_intent.get("work_intent") == "source_repair"
                        and original_intent.get("target_attempt") == original["attempt"]
                    )
                    or any(
                        attempt.get("review", {}).get("validated_outcome") == "success"
                        and attempt.get("candidate", {}).get("commit_sha")
                        and attempt["candidate"].get("base_commit_sha")
                        and attempt["candidate"]["commit_sha"]
                        != attempt["candidate"]["base_commit_sha"]
                        for attempt in evidence["attempts"][:-1]
                    )
                )
                and not (
                    original_intent.get("work_intent") == "evidence_only"
                    and original_intent.get("target_attempt") == original["attempt"]
                    and original_intent.get("candidate_commit_sha") == sha
                )
            )
        ):
            raise ValidationError(mismatch)
        if descendant_rejection:
            from stackos.host_mcp.service import invocation_timings

            execution = delivery.get("execution")
            if (
                delivery.get("cancelled")
                or (
                    execution is not None
                    and (
                        not isinstance(execution, dict)
                        or execution.get("finished") is not True
                        or execution.get("cancelled")
                        or (
                            execution.get("process_retirement") is not None
                            and (
                                not isinstance(execution["process_retirement"], dict)
                                or execution["process_retirement"].get("outcome")
                                not in {"stopped", "prevented"}
                            )
                        )
                        or (
                            execution.get("process_identity") is not None
                            and process_control_cls.observe_identity(execution["process_identity"])
                            != "stopped"
                        )
                    )
                )
                or any(
                    (
                        isinstance(execution, dict)
                        and execution.get("invocation_id")
                        and call.get("invocation_id") == execution["invocation_id"]
                    )
                    or (
                        call.get("host_key") == native.get("host_key")
                        and call.get("thread_id") == native["thread_id"]
                    )
                    for call in invocation_timings()
                )
            ):
                raise ValidationError("Evidence-only recovery requires retired native execution")
        returned = candidate_commit_fn(
            project_dir, result_outputs(result.get("outputs", "{}")).get("commit_sha"), base
        )
        if returned != sha:
            raise ValidationError(mismatch)
        return {"base_commit_sha": base, "commit_sha": sha}
    sha = intent["candidate_commit_sha"]
    if sha == occurrence["candidate"].get("base_commit_sha") and sha == prior.get("commit_sha"):
        return cast(dict[str, Any], occurrence["candidate"])
    # A separately accepted prerequisite can advance the receiving tree before
    # this ticket's revalidation. Admit only its exact current accepted candidate,
    # retaining this ticket's original base and full independent review scope.
    base = prior.get("base_commit_sha")
    prior_sha = prior.get("commit_sha")
    candidate = {"base_commit_sha": base, "commit_sha": sha}
    ticket = (brief or {}).get("ticket") or {}
    if (
        isinstance(base, str)
        and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", base)
        and isinstance(prior_sha, str)
        and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", prior_sha)
        and sha != prior_sha
        and delivery.get("validated_outcome") == "success"
        and prior_attempt.get("review", {}).get("validated_outcome") == "success"
        and occurrence["candidate"] in ({"base_commit_sha": sha}, candidate)
        and any(
            item.get("key") in ticket.get("dependency_keys", [])
            and item.get("key") != ticket.get("key")
            and item.get("project_id") == ticket.get("project_id")
            and item.get("status") == "complete"
            and (
                accepted := (item.get("completion_evidence_json") or {}).get(
                    "automatic_delivery", {}
                )
            )
            .get("candidate", {})
            .get("commit_sha")
            == sha
            and accepted.get("delivery", {}).get("validated_outcome") == "success"
            and accepted.get("review", {}).get("validated_outcome") == "success"
            for item in (brief or {}).get("dependencies", [])
        )
    ):
        candidate_commit_fn(project_dir, sha, prior_sha)
        git(project_dir, "merge-base", "--is-ancestor", base, prior_sha)
        return candidate
    raise ValidationError("Evidence-only intent does not match the prior candidate and base")


__all__ = [
    "archive_directory",
    "baseline",
    "candidate_commit",
    "committed_head",
    "evidence_only_candidate",
    "launch_baseline",
    "owned_work_receipt",
    "recovery_review_present",
    "require_delivery_directory",
    "retain_directory",
    "retain_mcp_config",
    "run_git",
    "same_directory",
    "snapshot_integrity",
    "worktree_snapshot",
]
