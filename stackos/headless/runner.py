"""End-to-end headless preflight, delivery runner, and tracker watch loop."""

from __future__ import annotations

import fcntl
import inspect
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal

from sqlalchemy import and_, func, or_
from sqlmodel import Session, col, select

from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine
from stackos.db.models import TrackerTask
from stackos.headless.config import (
    RepoContract,
    _configured_source_paths,
    _derive_default_gate_command,
    _load_bounded_slice_module,
    filter_contracts_by_project,
    inspect_repo_preset_pins,
    load_repo_contracts,
    resolve_contract_role_bindings,
    select_repo_contract_for_issue,
)
from stackos.headless.jail import (
    DeterministicGateResult,
    check_write_scope,
    matches_declared_path,
    resolve_declared_paths,
    run_deterministic_gate,
    snapshot_protected_control_state,
)
from stackos.headless.lease import (
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    HeadlessExecutionFence,
    LeaseHeartbeatMonitor,
    SliceLeaseConflictError,
    SliceLeaseCorruptError,
    SliceLeaseManager,
)
from stackos.headless.presets import VersionedPresetResolver
from stackos.headless.review import (
    ArbiterDecision,
    RawReviewerInvocation,
    ReviewerExecutionResult,
    ReviewerMode,
    arbitrate_reviews,
    execute_reviewer_with_fallback,
)
from stackos.headless.tracker import (
    OperationCall,
    ProjectTracker,
    TrackerError,
    comment_author_ref,
    connect_tracker,
    evaluate_parked_issue_resume,
    format_delivery_note,
    owner_hold_cleared,
    parse_iso,
)
from stackos.headless.vcs import github_auth_error, require_github_publisher
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES

_ISSUE_ID_RE = re.compile(r"^[A-Z][A-Z0-9]*-[1-9][0-9]*$")
_BUILDER_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "summary", "blocker_question", "recommendation"],
    "properties": {
        "status": {"type": "string", "enum": ["ready", "blocked"]},
        "summary": {"type": "string"},
        "blocker_question": {"type": ["string", "null"]},
        "recommendation": {"type": ["string", "null"]},
    },
}


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _root_checkout_dirty(repo_path: Path) -> bool:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_path,
        env=_load_bounded_slice_module().command_env(),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _assert_no_active_daemon_delivery(contract: RepoContract, settings: Settings) -> None:
    """Reject headless slice claim if daemon `task_delivery` or setup owns the project/repo."""
    if not settings.db_path.is_file():
        return
    repo_resolved = contract.repo_path.resolve()
    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            active_tasks = session.exec(
                select(TrackerTask).where(
                    or_(
                        and_(
                            col(TrackerTask.status).notin_(TERMINAL_TRACKER_STATUSES),
                            func.json_extract(TrackerTask.metadata_json, "$.delivery.status").in_(
                                ("queued", "running", "pausing", "manual")
                            ),
                        ),
                        func.json_extract(TrackerTask.metadata_json, "$.delivery.slot_reserved")
                        == 1,
                    )
                )
            ).all()
            for task in active_tasks:
                delivery = (task.metadata_json or {}).get("delivery") or {}
                raw_dir = delivery.get("project_dir")
                same_dir = False
                if isinstance(raw_dir, str) and raw_dir.strip():
                    with suppress(OSError):
                        p = Path(raw_dir).expanduser().resolve()
                        same_dir = (
                            p == repo_resolved
                            or p.is_relative_to(repo_resolved)
                            or repo_resolved.is_relative_to(p)
                        )
                if same_dir or (
                    contract.project_id is not None and task.project_id == contract.project_id
                ):
                    raise SliceLeaseConflictError(
                        f"Daemon task_delivery task {task.key!r} (project_id={task.project_id}, "
                        f"status={delivery.get('status')}) currently owns {contract.name}"
                    )
            from stackos.project_setup_execution import setup_directories

            for setup_dir in setup_directories(session):
                if not setup_dir:
                    continue
                p = Path(setup_dir).expanduser().resolve()
                if (
                    p == repo_resolved
                    or p.is_relative_to(repo_resolved)
                    or repo_resolved.is_relative_to(p)
                ):
                    raise SliceLeaseConflictError(
                        f"Active StackOS Project Setup owns {contract.name} ({setup_dir})"
                    )
    finally:
        engine.dispose()


@dataclass(frozen=True)
class PreflightReport:
    """`local_runtime` is this machine's readiness. `delivery_base` has one entry per repo."""

    ok: bool
    repos_config_path: str | None
    local_runtime: dict[str, Any]
    delivery_base: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _lease_store_readiness(settings: Settings) -> dict[str, Any]:
    lease_mgr = SliceLeaseManager(Path(settings.state_dir))
    try:
        reap_outcome = lease_mgr.reap_if_stale()
        snapshot = lease_mgr.inspect()
    except SliceLeaseCorruptError as exc:
        return {"ok": False, "store_path": str(lease_mgr.store_path), "error": str(exc)}
    return {
        "ok": True,
        "store_path": str(lease_mgr.store_path),
        "active_lease": snapshot.get("active_lease"),
        "reaped_stale_lease": reap_outcome.reaped,
        "reap_reason": reap_outcome.reason,
        "history_count": len(snapshot.get("history") or []),
    }


def _checkout_readiness(contract: RepoContract) -> dict[str, Any]:
    worktrees = contract.repo_path / ".worktrees"
    parent = worktrees if worktrees.exists() else contract.repo_path
    error = None
    if not (contract.repo_path / ".git").exists():
        error = f"{contract.repo_path} is not a Git checkout"
    elif not os.access(parent, os.W_OK | os.X_OK):
        error = f"{parent} is not writable, so no delivery worktree can be created"
    return {
        "name": contract.name,
        "repo_path": str(contract.repo_path),
        "project_id": contract.project_id,
        "workspace_binding_id": contract.workspace_binding_id,
        "ok": error is None,
        "error": error,
    }


def _missing_gate_error(contract: RepoContract) -> str:
    return (
        f"No deterministic gate command configured or detected for {contract.name}. "
        "Supply --gate-cmd or optional gateCommand in canonical repos.yaml."
    )


def _delivery_base_readiness(
    contract: RepoContract, resolver: VersionedPresetResolver
) -> dict[str, Any]:
    presets = resolver.resolve_contract_presets(contract)
    error = None
    if contract.source_revision is None:
        error = f"Base branch {contract.base_branch!r} not found in {contract.repo_path}"
    elif not contract.gate_command:
        error = _missing_gate_error(contract)
    ok = error is None and not any(p.hard_stop for p in presets)
    if contract.project_id is None:
        setup_receipt = "not_linked"
    elif resolver.setup_activation_pending(None, contract.project_id):
        setup_receipt = "activation_pending"
    else:
        setup_receipt = "no_pending_activation"
    return {
        "name": contract.name,
        "project_id": contract.project_id,
        "project_slug": contract.project_slug,
        "status": "READY" if ok else "ACTION_REQUIRED",
        "ok": ok,
        "base_branch": contract.base_branch,
        "source_revision": contract.source_revision,
        "error": error,
        "root_checkout_dirty": _root_checkout_dirty(contract.repo_path),
        "gate_command": list(contract.gate_command) if contract.gate_command else None,
        "setup_receipt": setup_receipt,
        "presets": [asdict(p) | {"preset_payload": None} for p in presets],
    }


def _probe_trackers(
    contracts: dict[str, RepoContract], settings: Settings, call: OperationCall | None
) -> dict[str, Any]:
    probes: list[dict[str, Any]] = []
    for project_id in dict.fromkeys(c.project_id for c in contracts.values()):
        probe: dict[str, Any] = {"project_id": project_id}
        try:
            tracker = connect_tracker(project_id, settings=settings, call=call)
            tracker.viewer_ref()
            probe |= {"ok": True, "provider": tracker.policy.provider}
        except TrackerError as exc:
            probe |= {"ok": False, "code": exc.code, "error": str(exc)}
        probes.append(probe)
    return {"ok": all(p["ok"] for p in probes), "projects": probes}


def _probe_publishers(contracts: dict[str, RepoContract]) -> dict[str, Any]:
    probes: list[dict[str, Any]] = []
    auth_errors: dict[str, str | None] = {}
    for name, contract in contracts.items():
        try:
            gh_bin = require_github_publisher(contract)
            if gh_bin not in auth_errors:
                auth_errors[gh_bin] = github_auth_error(gh_bin)
            error = auth_errors[gh_bin]
        except RuntimeError as exc:
            error = str(exc)
        probes.append({"name": name, "ok": error is None, "error": error})
    return {"ok": all(p["ok"] for p in probes), "repositories": probes}


def _probe_agent_hosts(
    contracts: dict[str, RepoContract],
    settings: Settings,
    *,
    reviewer_mode: ReviewerMode = "single",
    home: Path | None = None,
) -> dict[str, Any]:
    from stackos.host_mcp.service import _definition_by_key, managed_execution_error

    effective_home = home if home is not None else Path.home()
    project_probes: list[dict[str, Any]] = []
    referenced_hosts: list[str] = []
    for name, contract in contracts.items():
        try:
            resolved_roles = resolve_contract_role_bindings(
                contract,
                settings=settings,
                reviewer_mode=reviewer_mode,
            )
            role_summary = {
                role: {
                    "agent": spec["name"],
                    "host_key": spec["host_key"],
                    "model": spec.get("model"),
                }
                for role, spec in resolved_roles.items()
            }
            for spec in resolved_roles.values():
                hk = str(spec["host_key"])
                if hk not in referenced_hosts:
                    referenced_hosts.append(hk)
            project_probes.append(
                {
                    "name": name,
                    "project_id": contract.project_id,
                    "ok": True,
                    "roles": role_summary,
                    "error": None,
                }
            )
        except ValueError as exc:
            project_probes.append(
                {
                    "name": name,
                    "project_id": contract.project_id,
                    "ok": False,
                    "roles": {},
                    "error": str(exc),
                }
            )

    host_probes: list[dict[str, Any]] = []
    for host in referenced_hosts:
        err = managed_execution_error(host)
        definition = _definition_by_key(host)
        cli = definition.cli if definition is not None else None
        if err is None and (cli is None or cli(effective_home) is None):
            err = f"No {host} command was found"
        host_probes.append({"host_key": host, "ok": err is None, "error": err})

    ok = all(p["ok"] for p in project_probes) and all(h["ok"] for h in host_probes)
    return {"ok": ok, "projects": project_probes, "hosts": host_probes}


def run_preflight(
    *,
    project_selector: str | None = None,
    reviewer_mode: ReviewerMode = "single",
    settings: Settings | None = None,
    skip_network: bool = False,
    operation_call: OperationCall | None = None,
    preset_resolver: VersionedPresetResolver | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
) -> PreflightReport:
    """Report local runtime readiness and each selected repository's delivery base."""
    resolved_settings = settings if settings is not None else get_settings()
    config_path: Path | None = None
    selected: dict[str, RepoContract] = {}
    # Without --offline a missing repos.yaml is an error, because nothing can be delivered.
    if not (
        skip_network
        and project_selector is None
        and _load_bounded_slice_module().repos_config_absent(cwd=cwd, home=home)
    ):
        config_path, all_contracts = load_repo_contracts(
            project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
        )
        selected = filter_contracts_by_project(all_contracts, project_selector)

    checkouts = [_checkout_readiness(c) for c in selected.values()]
    local_runtime: dict[str, Any] = {
        "lease_store": _lease_store_readiness(resolved_settings),
        "checkouts": {"ok": all(c["ok"] for c in checkouts), "repositories": checkouts},
    }
    if skip_network:
        for key in ("tracker", "vcs", "agent_hosts"):
            local_runtime[key] = {"ok": True, "status": "skipped_offline"}
    else:
        local_runtime["tracker"] = _probe_trackers(selected, resolved_settings, operation_call)
        local_runtime["vcs"] = _probe_publishers(selected)
        local_runtime["agent_hosts"] = _probe_agent_hosts(
            selected,
            resolved_settings,
            reviewer_mode=reviewer_mode,
            home=home,
        )
    local_runtime["ok"] = all(part["ok"] for part in local_runtime.values())

    resolver = preset_resolver or VersionedPresetResolver(settings=resolved_settings)
    delivery_base = [_delivery_base_readiness(c, resolver) for c in selected.values()]
    return PreflightReport(
        ok=local_runtime["ok"] and all(entry["ok"] for entry in delivery_base),
        repos_config_path=str(config_path) if config_path else None,
        local_runtime=local_runtime,
        delivery_base=delivery_base,
    )


def prepare_or_resume_worktree(
    contract: RepoContract,
    issue_id: str,
    *,
    fetch_remote: bool = True,
) -> tuple[Path, Path, str, bool]:
    """Create `<repo>/.worktrees/<ISSUE_ID>` or safely resume an existing worktree."""
    bs = _load_bounded_slice_module()
    norm_issue = issue_id.strip().upper()
    if not _ISSUE_ID_RE.fullmatch(norm_issue):
        raise ValueError(f"Invalid issue identifier: {issue_id!r}")

    repo = contract.repo_path.resolve(strict=True)
    logs_dir = repo / ".stackos" / "runs" / norm_issue
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    worktree = repo / ".worktrees" / norm_issue
    checkout_file = logs_dir / "checkout.json"
    branch_name = f"stackos/{norm_issue}"

    if worktree.exists():
        if worktree.is_symlink() or not (worktree / ".git").exists():
            raise ValueError(f"Unsafe or corrupted existing worktree at {worktree}")
        if checkout_file.is_file():
            saved = json.loads(checkout_file.read_text(encoding="utf-8"))
            base_sha = str(saved["base"])
        else:
            base_sha = bs.git(worktree, logs_dir, "rev-parse", "HEAD")
            checkout_file.write_text(
                json.dumps({"repo": str(repo), "base": base_sha, "branch": branch_name}),
                encoding="utf-8",
            )
        return worktree, logs_dir, base_sha, True

    bs.git(repo, logs_dir, "check-ref-format", f"refs/heads/{contract.base_branch}")
    remote_ref = f"refs/remotes/origin/{contract.base_branch}"
    if fetch_remote:
        with suppress(subprocess.SubprocessError):
            bs.git(
                repo,
                logs_dir,
                "fetch",
                "origin",
                f"refs/heads/{contract.base_branch}:{remote_ref}",
            )

    ref_check = subprocess.run(
        ["git", "rev-parse", "--verify", remote_ref],
        cwd=repo,
        env=bs.command_env(),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    start_sha = (
        ref_check.stdout.strip()
        if ref_check.returncode == 0
        else bs.git(repo, logs_dir, "rev-parse", f"refs/heads/{contract.base_branch}")
    )

    branch_exists = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        cwd=repo,
        env=bs.command_env(),
        timeout=10,
        check=False,
    )
    if branch_exists.returncode == 0:
        bs.git(repo, logs_dir, "worktree", "add", str(worktree), branch_name)
    else:
        bs.git(repo, logs_dir, "worktree", "add", "-b", branch_name, str(worktree), start_sha)
    bs._seed_node_modules(repo, worktree)
    checkout_file.write_text(
        json.dumps({"repo": str(repo), "base": start_sha, "branch": branch_name}),
        encoding="utf-8",
    )
    return worktree, logs_dir, start_sha, False


def build_context_pack(
    contract: RepoContract,
    worktree: Path,
    logs_dir: Path,
    issue: dict[str, Any],
    *,
    owner_reply: str | None = None,
) -> Path:
    """Assemble the issue and governance context pack."""
    comments = [
        {
            "id": c.get("comment_ref"),
            "createdAt": c.get("createdAt"),
            "author": (c.get("user") or {}).get("name"),
            "body": c.get("body"),
        }
        for c in (issue.get("comments") or {}).get("nodes", [])
        if isinstance(c, dict)
    ]
    doc_anchors = [
        rel
        for rel in (
            "AGENTS.md",
            "HANDOFF.md",
            "DECISIONS.md",
            "docs/system/STACKOS.md",
            "docs/TASK_DELIVERY.md",
        )
        if (worktree / rel).is_file()
    ]
    pack = {
        "generated_at": _utc_now_iso(),
        "issue": {
            "id": issue.get("issue_ref"),
            "identifier": issue.get("identifier"),
            "title": issue.get("title"),
            "description": issue.get("description"),
            "comments": comments,
            "latest_owner_reply": owner_reply,
        },
        "repository": {
            "name": contract.name,
            "project_id": contract.project_id,
            "project_slug": contract.project_slug,
            "worktree": str(worktree),
            "base_branch": contract.base_branch,
            "max_files": contract.max_files,
            "allowed_write_globs": (
                list(contract.allowed_write_globs) if contract.allowed_write_globs else None
            ),
            "gate_command": list(contract.gate_command) if contract.gate_command else None,
            "doc_anchors": doc_anchors,
        },
    }
    pack_path = logs_dir / "context-pack.json"
    pack_path.write_text(json.dumps(pack, indent=2, sort_keys=True), encoding="utf-8")
    return pack_path


def _builder_stage_envelope(fix_iter: int) -> dict[str, Any]:
    """Build the managed headless stage-boundary envelope for `build_iter_N`."""
    build_stage = f"build_iter_{fix_iter}"
    gate_stage = f"gate_iter_{fix_iter}"
    review_stage = f"review_iter_{fix_iter}"
    pipeline = f"{build_stage} -> {gate_stage} -> {review_stage}"
    return {
        "controller": "stackos.headless",
        "role": "delivery_agent",
        "stage": build_stage,
        "pipeline": pipeline,
        "stages": [build_stage, gate_stage, review_stage],
        "ready_transition": (
            f"Returning status='ready' completes {build_stage} and triggers the outer "
            f"deterministic proof gate ({gate_stage}) followed by the configured independent "
            f"review_agent ({review_stage}). Do not self-block solely because outer gate "
            "verification or independent review has not run inside this builder turn."
        ),
    }


def _builder_stage_boundary_instructions(fix_iter: int) -> str:
    """Authoritative stage-boundary notice appended to `delivery_agent` instructions."""
    envelope = _builder_stage_envelope(fix_iter)
    return (
        "StackOS Managed Headless Stage Boundary:\n"
        f"- You are executing as the configured `delivery_agent` in stage `{envelope['stage']}` "
        f"of a StackOS-managed pipeline (`{envelope['pipeline']}`).\n"
        f"- {envelope['ready_transition']}\n"
        '- Reserve `status: "blocked"` strictly for genuine scope ambiguity, missing external '
        "prerequisites, or write-scope blockers requiring owner direction."
    )


def _default_host_builder_runner(
    contract: RepoContract,
    worktree: Path,
    prompt_payload: dict[str, Any],
    *,
    settings: Settings | None = None,
    execution_fence: HeadlessExecutionFence | None = None,
) -> dict[str, Any]:
    from stackos.host_mcp import run_agent
    from stackos.host_mcp.agent_execution import ManagedProcessControl
    from stackos.host_mcp.discovery import scrubbed_controller_secrets_scope
    from stackos.host_mcp.service import (
        ActiveInvocation,
        AgentExecutionScope,
        effective_agent_sandbox,
    )

    resolved_roles = resolve_contract_role_bindings(
        contract,
        settings=settings,
        worktree=worktree,
        include_delivery=True,
        include_review=False,
    )
    agent = resolved_roles["delivery_agent"]
    host_key = str(agent["host_key"])
    fix_iter = int(prompt_payload.get("fix_iteration") or 0)
    effective_payload = (
        prompt_payload
        if "stage_envelope" in prompt_payload
        else {
            **prompt_payload,
            "stage": f"build_iter_{fix_iter}",
            "stage_envelope": _builder_stage_envelope(fix_iter),
        }
    )
    instructions = f"{agent['instructions']}\n\n{_builder_stage_boundary_instructions(fix_iter)}"
    sandbox = effective_agent_sandbox(
        host_key,
        "workspace-write",
        agent.get("native_settings") if isinstance(agent.get("native_settings"), dict) else None,
    )
    selection = {
        key: agent[key]
        for key in ("model", "model_reasoning_effort", "provider", "profile")
        if agent.get(key) is not None
    }
    native_kw = (
        {"native_settings": agent["native_settings"]}
        if agent.get("source_ref") and isinstance(agent.get("native_settings"), dict)
        else {}
    )
    issue_key = str(effective_payload.get("issue_id") or "HEADLESS").upper()
    scope = AgentExecutionScope(
        project_id=contract.project_id if (contract.project_id and contract.project_id > 0) else 1,
        task_key=f"headless:{issue_key}",
        ticket_key=issue_key,
        agent=str(agent["name"]),
        attempt=fix_iter + 1,
        phase=f"build_iter_{fix_iter}",
    )
    spawned: list[tuple[str, ManagedProcessControl]] = []

    def _on_started(inv: ActiveInvocation) -> None:
        if execution_fence is not None:
            tok = execution_fence.register_spawned_control(
                f"builder:{host_key}", inv.process_control
            )
            spawned.append((tok, inv.process_control))

    res = None
    try:
        with scrubbed_controller_secrets_scope():
            res = run_agent(
                host_key,
                worktree,
                instructions,
                json.dumps(effective_payload),
                _BUILDER_OUTPUT_SCHEMA,
                sandbox=sandbox,
                execution_scope=scope if execution_fence is not None else None,
                launch_allowed=(
                    execution_fence.is_lease_held if execution_fence is not None else None
                ),
                on_process_started=_on_started if execution_fence is not None else None,
                **selection,
                **native_kw,
            )
    finally:
        if execution_fence is not None:
            for tok, ctrl in spawned:
                execution_fence.retire_control(
                    tok, ctrl, cancel=not bool(res is not None and res.exit_code == 0)
                )
    if res is None or not res.ok or not isinstance(res.result, dict):
        err = res.error if res is not None else "Builder execution failed"
        code = res.exit_code if res is not None else None
        return {
            "status": "blocked",
            "summary": err or f"Builder exited with {code}",
        }
    raw_summary = res.result.get("summary")
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        return {
            "status": "blocked",
            "summary": "Builder returned an empty summary",
        }
    return res.result


def _default_host_reviewer_factory(
    contract: RepoContract,
    worktree: Path,
    reviewer_mode: ReviewerMode,
    review_context: dict[str, Any],
    *,
    settings: Settings | None = None,
    execution_fence: HeadlessExecutionFence | None = None,
) -> list[tuple[str, Callable[[int], RawReviewerInvocation]]]:
    from stackos.headless.review import STRICT_REVIEW_OUTPUT_JSON_SCHEMA
    from stackos.host_mcp import run_agent
    from stackos.host_mcp.agent_execution import ManagedProcessControl
    from stackos.host_mcp.discovery import scrubbed_controller_secrets_scope
    from stackos.host_mcp.service import (
        ActiveInvocation,
        AgentExecutionScope,
        agent_review_sandbox,
        effective_agent_sandbox,
    )

    resolved_reviewers = resolve_contract_role_bindings(
        contract,
        settings=settings,
        worktree=worktree,
        reviewer_mode=reviewer_mode,
        include_delivery=False,
        include_review=True,
    )
    strict_schema = STRICT_REVIEW_OUTPUT_JSON_SCHEMA
    issue_key = str(review_context.get("issue_id") or "HEADLESS").upper()

    callers: list[tuple[str, Callable[[int], RawReviewerInvocation]]] = []
    for role_key, agent_spec in resolved_reviewers.items():

        def _make_call(
            rid: str = role_key, spec: dict[str, Any] = agent_spec
        ) -> Callable[[int], RawReviewerInvocation]:
            hk = str(spec["host_key"])
            agent_name = str(spec["name"])
            role_instructions = str(spec["instructions"])
            native = (
                spec["native_settings"] if isinstance(spec.get("native_settings"), dict) else None
            )
            review_sandbox = effective_agent_sandbox(
                hk,
                agent_review_sandbox(hk),
                native,
            )
            selection = {
                key: spec[key]
                for key in ("model", "model_reasoning_effort", "provider", "profile")
                if spec.get(key) is not None
            }
            native_kw = (
                {"native_settings": native} if spec.get("source_ref") and native is not None else {}
            )

            def _invoke(attempt_num: int) -> RawReviewerInvocation:
                payload = {**review_context, "reviewer_id": rid, "review_attempt": attempt_num}
                scope = AgentExecutionScope(
                    project_id=(
                        contract.project_id
                        if (contract.project_id and contract.project_id > 0)
                        else 1
                    ),
                    task_key=f"headless:{issue_key}",
                    ticket_key=issue_key,
                    agent=agent_name,
                    attempt=attempt_num,
                    phase=f"review:{rid}",
                )
                spawned: list[tuple[str, ManagedProcessControl]] = []

                def _on_started(inv: ActiveInvocation) -> None:
                    if execution_fence is not None:
                        tok = execution_fence.register_spawned_control(
                            f"reviewer:{rid}:{hk}", inv.process_control
                        )
                        spawned.append((tok, inv.process_control))

                res = None
                try:
                    with scrubbed_controller_secrets_scope():
                        res = run_agent(
                            hk,
                            worktree,
                            role_instructions,
                            json.dumps(payload),
                            strict_schema,
                            sandbox=review_sandbox,
                            execution_scope=scope if execution_fence is not None else None,
                            launch_allowed=(
                                execution_fence.is_lease_held
                                if execution_fence is not None
                                else None
                            ),
                            on_process_started=_on_started if execution_fence is not None else None,
                            **selection,
                            **native_kw,
                        )
                finally:
                    if execution_fence is not None:
                        for tok, ctrl in spawned:
                            execution_fence.retire_control(
                                tok,
                                ctrl,
                                cancel=not bool(res is not None and res.exit_code == 0),
                            )
                assert res is not None
                auth_terminal = (
                    res.exit_code == 0
                    and res.raw_text is not None
                    and not (
                        isinstance(res.error, str)
                        and (
                            "Antigravity terminal failure" in res.error
                            or "missing terminal" in res.error
                            or "conversation identity" in res.error
                            or "session identity" in res.error
                        )
                    )
                )
                return RawReviewerInvocation(
                    structured_output=res.result if isinstance(res.result, dict) else None,
                    raw_text=res.raw_text if auth_terminal else None,
                    error=res.error,
                    exit_code=res.exit_code if res.exit_code is not None else 1,
                    thread_id=res.thread_id,
                    authenticated_terminal=auth_terminal,
                )

            return _invoke

        callers.append((role_key, _make_call()))
    return callers


def _extract_url_from_output(output: str) -> str | None:
    stripped = output.strip()
    if stripped.startswith("{"):
        with suppress(ValueError):
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                for key in ("html_url", "url", "pr_url"):
                    val = parsed.get(key)
                    if isinstance(val, str) and val.startswith("https://github.com/"):
                        return val
    for line in reversed(output.splitlines()):
        candidate = line.strip()
        if candidate.startswith("https://github.com/"):
            return candidate
    return None


def _publish_draft_pr(
    worktree: Path,
    logs_dir: Path,
    contract: RepoContract,
    issue: dict[str, Any],
    *,
    tree_sha: str,
    base_sha: str,
    allowed_write_globs: tuple[str, ...] | None = None,
    max_files: int | None = None,
    baseline_control_snapshot: dict[str, str] | None = None,
    declared_paths: tuple[str, ...] = (),
) -> str:
    """Verify approved candidate tree SHA, commit without drift, and open/update a `--draft` PR."""
    bs = _load_bounded_slice_module()
    issue_key = str(issue["identifier"]).upper()
    branch = f"stackos/{issue_key}"
    title = f"{issue_key}: {issue.get('title') or 'Headless delivery'}"

    effective_globs = (
        allowed_write_globs if allowed_write_globs is not None else contract.allowed_write_globs
    )
    effective_max = max_files if max_files is not None else contract.max_files
    pub_scope = check_write_scope(
        worktree,
        base_sha,
        allowed_write_globs=effective_globs,
        max_files=effective_max,
        require_non_empty=True,
        baseline_control_snapshot=baseline_control_snapshot,
        declared_paths=declared_paths,
    )
    if not pub_scope.ok:
        raise RuntimeError(
            f"Refusing publication due to post-review write-scope drift: {pub_scope.reason}"
        )

    bs.git(worktree, logs_dir, "add", "-A")
    staged_tree = bs.git(worktree, logs_dir, "write-tree")
    if staged_tree != tree_sha:
        raise RuntimeError(
            f"Refusing publication: staged tree {staged_tree} drifted from approved tree {tree_sha}"
        )
    status = bs.git(worktree, logs_dir, "status", "--porcelain")
    if status.strip():
        bs.git(
            worktree,
            logs_dir,
            "commit",
            "-m",
            f"{issue_key}: {issue.get('title') or 'Implement slice'}",
        )
    committed_tree = bs.git(worktree, logs_dir, "rev-parse", "HEAD^{tree}")
    if committed_tree != tree_sha:
        raise RuntimeError(
            f"Refusing publication: committed tree {committed_tree} != approved tree {tree_sha}"
        )
    if bs.git(worktree, logs_dir, "status", "--porcelain").strip():
        raise RuntimeError("Refusing publication: worktree became dirty immediately after commit")
    head_sha = bs.git(worktree, logs_dir, "rev-parse", "HEAD")
    body = (
        f"Closes {issue_key}\n\n"
        f"- Base: `{base_sha[:12]}` (`{contract.base_branch}`)\n"
        f"- Verified Commit: `{head_sha[:12]}` (tree `{tree_sha[:12]}`)\n"
        "- Deterministic gate & StackOS independent review passed."
    )

    gh_bin = require_github_publisher(contract)
    bs.git(worktree, logs_dir, "push", "-u", "origin", f"{head_sha}:refs/heads/{branch}")
    view_proc = subprocess.run(
        [gh_bin, "pr", "view", branch, "--json", "url"],
        cwd=worktree,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if view_proc.returncode == 0:
        existing_url = _extract_url_from_output(view_proc.stdout)
        if existing_url:
            return existing_url

    create_proc = subprocess.run(
        [
            gh_bin,
            "pr",
            "create",
            "--draft",
            "--base",
            contract.base_branch,
            "--head",
            branch,
            "--title",
            title,
            "--body",
            body,
        ],
        cwd=worktree,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    parsed_url = _extract_url_from_output(create_proc.stdout)
    if parsed_url:
        return parsed_url
    raise RuntimeError("Draft PR created, but GitHub URL could not be parsed from CLI output")


@dataclass(frozen=True)
class DeliverOutcome:
    issue_id: str
    status: Literal[
        "published_draft_pr",
        "escalated_needs_owner",
        "review_transport_blocked",
        "dry_run_ready",
    ]
    worktree_path: str
    logs_dir: str
    pr_url: str | None = None
    comment_id: str | None = None
    degraded_quorum: bool = False
    fix_iterations_used: int = 0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _require_presets(contract: RepoContract, resolver: VersionedPresetResolver) -> None:
    hard_stops = [p for p in resolver.resolve_contract_presets(contract) if p.hard_stop]
    if hard_stops:
        raise RuntimeError(
            f"Preset preflight hard-stopped for {contract.name}: "
            + "; ".join(f"{p.code} ({p.message})" for p in hard_stops)
        )


def _lookup_tracker(
    contracts: dict[str, RepoContract], connect: Callable[[int | None], ProjectTracker]
) -> ProjectTracker:
    """Return the tracker that can look up an issue before it is routed to a repository."""
    project_ids = list(dict.fromkeys(c.project_id for c in contracts.values()))
    if len(project_ids) == 1:
        return connect(project_ids[0])
    trackers: dict[str, ProjectTracker] = {}
    detail = "the selected projects use different accounts"
    for project_id in project_ids:
        try:
            tracker = connect(project_id)
        except TrackerError as exc:
            if exc.code == "DAEMON_UNAVAILABLE":
                raise
            detail = str(exc)
            break
        trackers[tracker.credential_ref] = tracker
    else:
        if len(trackers) == 1:
            return next(iter(trackers.values()))
    raise TrackerError(
        "PROJECT_REQUIRED",
        f"No single tracker account covers this issue: {detail}. Pass --project.",
    )


def deliver_issue(
    issue_identifier: str,
    *,
    project_selector: str | None = None,
    reviewer_mode: ReviewerMode = "single",
    max_files_override: int | None = None,
    gate_command_override: tuple[str, ...] | None = None,
    allowed_globs_override: tuple[str, ...] | None = None,
    max_fix_iterations: int = 2,
    heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    dry_run: bool = False,
    owner_reply: str | None = None,
    owner_reply_id: str | None = None,
    owner_author_id: str | None = None,
    owner_label: str | None = None,
    increment_claim_resume: bool = False,
    settings: Settings | None = None,
    operation_call: OperationCall | None = None,
    preset_resolver: VersionedPresetResolver | None = None,
    builder_fn: Callable[[RepoContract, Path, dict[str, Any]], dict[str, Any]] | None = None,
    reviewer_factory: (
        Callable[
            [RepoContract, Path, ReviewerMode, dict[str, Any]],
            list[tuple[str, Callable[[int], RawReviewerInvocation]]],
        ]
        | None
    ) = None,
    publish_fn: Callable[..., str] | None = None,
    fetch_remote: bool = True,
    cwd: Path | None = None,
    home: Path | None = None,
) -> DeliverOutcome:
    """Execute one bounded headless delivery slice under the single-active-slice lease."""
    resolved_settings = settings if settings is not None else get_settings()

    def connect(project_id: int | None) -> ProjectTracker:
        return connect_tracker(
            project_id, settings=resolved_settings, call=operation_call, owner_label=owner_label
        )

    _, all_contracts = load_repo_contracts(
        project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
    )
    scoped_contracts = filter_contracts_by_project(all_contracts, project_selector)
    tracker = _lookup_tracker(scoped_contracts, connect)
    issue = tracker.fetch_issue(issue_identifier)
    issue_key = str(issue["identifier"]).upper()
    contract = select_repo_contract_for_issue(scoped_contracts, issue)
    if contract.project_id != tracker.policy.project_id:
        # Refs belong to one project, so read the issue again as the routed project.
        tracker = connect(contract.project_id)
        issue = tracker.fetch_issue(issue_key)
    policy = tracker.policy

    resolver = preset_resolver or VersionedPresetResolver(settings=resolved_settings)
    _require_presets(contract, resolver)
    if publish_fn is None:
        require_github_publisher(contract)

    effective_gate = gate_command_override or contract.gate_command
    if not effective_gate:
        raise RuntimeError(_missing_gate_error(contract))
    effective_max_files = max_files_override or contract.max_files
    effective_globs = (
        allowed_globs_override
        if allowed_globs_override is not None
        else contract.allowed_write_globs
    )

    lease_mgr = SliceLeaseManager(Path(resolved_settings.state_dir))
    _assert_no_active_daemon_delivery(contract, resolved_settings)
    provisional_worktree = contract.repo_path / ".worktrees" / issue_key
    lease = lease_mgr.acquire(
        issue_id=issue_key,
        worktree_path=provisional_worktree,
        project_id=contract.project_id,
        repo_path=contract.repo_path,
        phase="dry_run" if dry_run else "prepare",
    )
    execution_fence = HeadlessExecutionFence(lease_mgr, lease.leaseId)
    lease_final_status = "failed"
    lease_summary: dict[str, Any] = {}
    logs_dir: Path | None = None
    claimed_owner_reply = False
    execution_dispatched = False

    try:
        try:
            _assert_no_active_daemon_delivery(contract, resolved_settings)
        except SliceLeaseConflictError:
            lease_final_status = "conflict"
            raise

        worktree, logs_dir, base_sha, resumed = prepare_or_resume_worktree(
            contract, issue_key, fetch_remote=fetch_remote
        )
        lease_mgr.heartbeat(lease.leaseId, worktree_path=worktree)
        if base_sha != contract.source_revision:
            # A fetch or a resumed worktree selected another revision. Its files decide.
            contract = replace(
                contract,
                source_revision=base_sha,
                base_ref_preset_pins=inspect_repo_preset_pins(
                    contract.repo_path,
                    git_ref=base_sha,
                    extra_paths=_configured_source_paths(contract.delivery_config),
                ),
            )
            _require_presets(contract, resolver)
            if contract.gate_is_derived:
                gate = _derive_default_gate_command(contract.repo_path, base_sha)
                contract = replace(contract, gate_command=gate)
                effective_gate = gate_command_override or gate
                if not effective_gate:
                    raise RuntimeError(_missing_gate_error(contract))
        declared_paths = resolve_declared_paths(
            worktree, contract.declared_role_paths, repo_root=contract.repo_path
        )

        if owner_reply_id is not None and not dry_run:
            refreshed_issue = tracker.fetch_issue(issue_key)
            if not owner_hold_cleared(refreshed_issue, policy.owner_label):
                lease_final_status = "parked"
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {issue_key}: label {policy.owner_label!r} "
                    "re-appeared, or the label list may be incomplete"
                )
            matched_comments = [
                c
                for c in refreshed_issue["comments"]["nodes"]
                if c.get("comment_ref") == owner_reply_id
            ]
            verified_author_id = (
                comment_author_ref(matched_comments[-1]) if matched_comments else None
            )
            if (
                verified_author_id is None
                or verified_author_id not in tracker.authorized_owner_refs(refreshed_issue)
            ):
                lease_final_status = "parked"
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {issue_key}: comment {owner_reply_id!r} "
                    "is missing or not from an authorized owner"
                )
            if owner_author_id is not None and verified_author_id != owner_author_id:
                lease_final_status = "parked"
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {issue_key}: owner author mismatch "
                    f"on {owner_reply_id!r}"
                )
            verified_body = str(matched_comments[-1].get("body") or owner_reply or "")
            try:
                _claim_owner_reply(
                    logs_dir,
                    issue_id=issue_key,
                    comment_id=owner_reply_id,
                    authorized_owner_id=verified_author_id,
                    reply_body=verified_body,
                    reply_created_at=str(matched_comments[-1]["createdAt"]),
                    lease_id=lease.leaseId,
                    increment_resume=increment_claim_resume,
                    holder_owns_slice_lease=True,
                )
            except SliceLeaseConflictError:
                lease_final_status = "parked"
                raise
            claimed_owner_reply = True
            owner_reply = verified_body
            issue = refreshed_issue

        baseline_snapshot_path = logs_dir / "control-snapshot.json"
        baseline_control_snapshot = snapshot_protected_control_state(worktree, declared_paths)
        if baseline_snapshot_path.is_file():
            # A role declared after the first run has no saved entry. Its earlier edits still
            # show in the diff against the base commit.
            baseline_control_snapshot = {
                key: value
                for key, value in baseline_control_snapshot.items()
                if matches_declared_path(key, declared_paths)
            } | json.loads(baseline_snapshot_path.read_text(encoding="utf-8"))
        else:
            baseline_snapshot_path.write_text(
                json.dumps(baseline_control_snapshot, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        context_pack_path = build_context_pack(
            contract, worktree, logs_dir, issue, owner_reply=owner_reply
        )

        if dry_run:
            wt_state = "resumed" if resumed else "created"
            lease_final_status = "dry_run_ready"
            return DeliverOutcome(
                issue_id=issue_key,
                status="dry_run_ready",
                worktree_path=str(worktree),
                logs_dir=str(logs_dir),
                reason=(
                    f"Dry-run prepared worktree ({wt_state}) with context pack "
                    f"{context_pack_path.name}"
                ),
            )

        if builder_fn is None:
            resolve_contract_role_bindings(
                contract,
                settings=resolved_settings,
                worktree=worktree,
                reviewer_mode=reviewer_mode,
                include_delivery=True,
                include_review=reviewer_factory is None,
            )

        def park(status: str, reason: str, **details: Any) -> None:
            assert logs_dir is not None
            _write_parked_state(
                logs_dir, issue_id=issue_key, status=status, reason=reason, **details
            )
            if claimed_owner_reply and owner_reply_id is not None:
                _complete_owner_reply_claim(
                    logs_dir,
                    issue_id=issue_key,
                    comment_id=owner_reply_id,
                    expected_lease_id=lease.leaseId,
                )

        def escalate(
            fix_iter: int, *, question: str, recommendation: str, step: str, reason: str
        ) -> DeliverOutcome:
            nonlocal lease_final_status
            try:
                comment_id = tracker.escalate(
                    issue,
                    question=question,
                    recommendation=recommendation,
                    blocked_step=f"{step}: {reason}",
                    attempt=lease.leaseId,
                )
            except TrackerError as exc:
                park(
                    "escalation_incomplete",
                    f"{reason}. The issue was not fully updated: {exc}",
                    comment_id=None,
                )
                raise
            park("needs_owner", reason, comment_id=comment_id)
            lease_final_status = "escalated"
            return DeliverOutcome(
                issue_id=issue_key,
                status="escalated_needs_owner",
                worktree_path=str(worktree),
                logs_dir=str(logs_dir),
                comment_id=comment_id,
                fix_iterations_used=fix_iter,
                reason=reason,
            )

        with LeaseHeartbeatMonitor(
            lease_mgr,
            lease.leaseId,
            interval_seconds=heartbeat_interval_seconds,
            on_lease_lost=execution_fence.fence_lost_lease,
        ) as hb:
            tracker.transition(issue, policy.working_state, attempt=lease.leaseId)
            run_builder = builder_fn or (
                lambda c, wt, pp: _default_host_builder_runner(
                    c,
                    wt,
                    pp,
                    settings=resolved_settings,
                    execution_fence=execution_fence,
                )
            )
            make_reviewers = reviewer_factory or (
                lambda c, wt, rm, rc: _default_host_reviewer_factory(
                    c,
                    wt,
                    rm,
                    rc,
                    settings=resolved_settings,
                    execution_fence=execution_fence,
                )
            )
            publish = publish_fn or _publish_draft_pr

            feedback: dict[str, Any] | None = None
            last_gate: DeterministicGateResult | None = None
            last_arbiter: ArbiterDecision | None = None

            for fix_iter in range(max_fix_iterations + 1):
                stage_name = f"build_iter_{fix_iter}"
                hb.set_phase(stage_name)
                builder_prompt = {
                    "issue_id": issue_key,
                    "context_pack_path": str(context_pack_path),
                    "base_sha": base_sha,
                    "fix_iteration": fix_iter,
                    "stage": stage_name,
                    "stage_envelope": _builder_stage_envelope(fix_iter),
                    "prior_feedback": feedback,
                    "owner_reply": owner_reply,
                }
                execution_dispatched = True
                builder_res = run_builder(contract, worktree, builder_prompt)
                if builder_res.get("status") == "blocked":
                    raw_q = builder_res.get("blocker_question")
                    raw_rec = builder_res.get("recommendation")
                    question = (
                        raw_q.strip()
                        if isinstance(raw_q, str) and raw_q.strip()
                        else f"How should {issue_key} proceed past builder blocker?"
                    )
                    rec = (
                        raw_rec.strip()
                        if isinstance(raw_rec, str) and raw_rec.strip()
                        else (
                            "Clarify scope or grant the missing prerequisite, "
                            f"then remove `{policy.owner_label}`."
                        )
                    )
                    return escalate(
                        fix_iter,
                        question=question,
                        recommendation=rec,
                        step=f"build (iteration {fix_iter})",
                        reason=str(builder_res.get("summary") or "Builder reported blocked status"),
                    )

                hb.set_phase(f"gate_iter_{fix_iter}")
                last_gate = run_deterministic_gate(
                    worktree,
                    logs_dir,
                    effective_gate,
                    base_sha=base_sha,
                    allowed_write_globs=effective_globs,
                    max_files=effective_max_files,
                    baseline_control_snapshot=baseline_control_snapshot,
                    declared_paths=declared_paths,
                    execution_fence=execution_fence,
                )
                # Write-scope or protected-file jail violations escalate immediately.
                if not last_gate.write_scope.ok:
                    return escalate(
                        fix_iter,
                        question=(
                            f"Authorize out-of-scope file edits for {issue_key} "
                            "or keep write scope strict?"
                        ),
                        recommendation=(
                            "Revert unauthorized edits or widen allowedWriteGlobs explicitly."
                        ),
                        step="write-scope-jail",
                        reason=last_gate.write_scope.reason or "Write-scope jail violation",
                    )

                if not last_gate.ok:
                    if fix_iter < max_fix_iterations:
                        feedback = {
                            "kind": "deterministic_gate_failed",
                            "reason": last_gate.reason,
                            "log_path": last_gate.log_path,
                        }
                        continue
                    return escalate(
                        fix_iter,
                        question=(
                            f"How should {issue_key} resolve deterministic proof failure "
                            f"after {fix_iter + 1} pass(es)?"
                        ),
                        recommendation=(
                            f"Inspect {last_gate.log_path} in the preserved worktree "
                            f"and reply after clearing `{policy.owner_label}`."
                        ),
                        step="deterministic-gate",
                        reason=last_gate.reason or "Deterministic proof gate failed",
                    )

                hb.set_phase(f"review_iter_{fix_iter}")
                assert last_gate.tree_sha is not None
                rev_ctx = {
                    "issue_id": issue_key,
                    "base_sha": base_sha,
                    "candidate_tree_sha": last_gate.tree_sha,
                    "touched_files": list(last_gate.write_scope.touched_files),
                    "proof_receipt_path": last_gate.receipt_path,
                }
                reviewer_specs = make_reviewers(contract, worktree, reviewer_mode, rev_ctx)
                rev_results: list[ReviewerExecutionResult] = []
                for rev_id, invoke_fn in reviewer_specs:
                    rev_results.append(
                        execute_reviewer_with_fallback(
                            rev_id,
                            invoke_fn,
                            artifacts_dir=logs_dir,
                            expected_tree=last_gate.tree_sha,
                            max_retries=1,
                        )
                    )

                last_arbiter = arbitrate_reviews(
                    rev_results,
                    mode=reviewer_mode,
                    expected_reviewers=len(reviewer_specs),
                    deterministic_gate_green=True,
                    fix_iteration=fix_iter,
                    max_fix_iterations=max_fix_iterations,
                )
                (logs_dir / f"arbiter-iter-{fix_iter}.json").write_text(
                    json.dumps(last_arbiter.to_dict(), indent=2, sort_keys=True),
                    encoding="utf-8",
                )

                if last_arbiter.decision == "PARKED":
                    park(
                        last_arbiter.park_status or "review_transport_blocked",
                        last_arbiter.reason,
                        comment_id=None,
                        raw_artifacts=list(last_arbiter.raw_artifact_paths),
                    )
                    lease_final_status = "parked"
                    return DeliverOutcome(
                        issue_id=issue_key,
                        status="review_transport_blocked",
                        worktree_path=str(worktree),
                        logs_dir=str(logs_dir),
                        fix_iterations_used=fix_iter,
                        reason=last_arbiter.reason,
                    )

                if last_arbiter.decision == "BLOCK":
                    if last_arbiter.next_action == "builder_fix_loop":
                        feedback = {
                            "kind": "review_blocked",
                            "reason": last_arbiter.reason,
                            "blocking_findings": [
                                f.model_dump(mode="json") for f in last_arbiter.blocking_findings
                            ],
                        }
                        continue
                    if last_arbiter.blocking_findings:
                        f0 = last_arbiter.blocking_findings[0]
                        top_finding = f"{f0.severity} {f0.file}:{f0.line} - {f0.title}"
                    else:
                        top_finding = last_arbiter.reason
                    return escalate(
                        fix_iter,
                        question=(
                            f"Reviewer remained BLOCK after {fix_iter + 1} pass(es) "
                            f"({top_finding}). How should we proceed?"
                        ),
                        recommendation=(
                            "Provide architectural direction in an issue comment "
                            f"and remove `{policy.owner_label}` to resume this worktree."
                        ),
                        step="review-arbiter",
                        reason=last_arbiter.reason,
                    )

                # Arbiter PASS!
                hb.set_phase("publish")
                pub_sig = inspect.signature(publish)
                pub_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in pub_sig.parameters.values()
                )
                pub_kwargs: dict[str, Any] = {
                    "tree_sha": last_gate.tree_sha,
                    "base_sha": base_sha,
                }
                if pub_var_kw or "allowed_write_globs" in pub_sig.parameters:
                    pub_kwargs["allowed_write_globs"] = effective_globs
                if pub_var_kw or "max_files" in pub_sig.parameters:
                    pub_kwargs["max_files"] = effective_max_files
                if pub_var_kw or "baseline_control_snapshot" in pub_sig.parameters:
                    pub_kwargs["baseline_control_snapshot"] = baseline_control_snapshot
                if pub_var_kw or "declared_paths" in pub_sig.parameters:
                    pub_kwargs["declared_paths"] = declared_paths
                pr_url = publish(
                    worktree,
                    logs_dir,
                    contract,
                    issue,
                    **pub_kwargs,
                )
                lease_summary = {"pr_url": pr_url, "degraded_quorum": last_arbiter.degraded_quorum}
                if owner_reply_id is not None:
                    _complete_owner_reply_claim(
                        logs_dir,
                        issue_id=issue_key,
                        comment_id=owner_reply_id,
                        expected_lease_id=lease.leaseId,
                    )
                (logs_dir / "parked.json").unlink(missing_ok=True)
                quorum_note = (
                    " (2-of-3 degraded quorum logged for audit)"
                    if last_arbiter.degraded_quorum
                    else ""
                )
                try:
                    tracker.transition(issue, policy.review_state, attempt=lease.leaseId)
                    comment_id = tracker.post_comment(
                        issue,
                        format_delivery_note(issue_id=issue_key, pr_url=pr_url, note=quorum_note),
                        attempt=lease.leaseId,
                    )
                except TrackerError as exc:
                    raise TrackerError(
                        exc.code,
                        f"Draft PR {pr_url} is open, but {issue_key} is out of date: {exc}",
                    ) from None
                lease_final_status = "completed"
                return DeliverOutcome(
                    issue_id=issue_key,
                    status="published_draft_pr",
                    worktree_path=str(worktree),
                    logs_dir=str(logs_dir),
                    pr_url=pr_url,
                    comment_id=comment_id,
                    degraded_quorum=last_arbiter.degraded_quorum,
                    fix_iterations_used=fix_iter,
                    reason=last_arbiter.reason,
                )

            raise RuntimeError("Delivery loop exited unexpectedly without terminal decision")
    finally:
        if claimed_owner_reply and logs_dir is not None and owner_reply_id is not None:
            if not execution_dispatched:
                _release_unexecuted_owner_reply_claim(
                    logs_dir,
                    comment_id=owner_reply_id,
                    expected_lease_id=lease.leaseId,
                )
            elif lease_final_status == "failed":
                _complete_owner_reply_claim(
                    logs_dir,
                    issue_id=issue_key,
                    comment_id=owner_reply_id,
                    expected_lease_id=lease.leaseId,
                    terminal_status="failed",
                )
        execution_fence.retire_all_active()
        lease_mgr.release(lease.leaseId, final_status=lease_final_status, summary=lease_summary)


@contextmanager
def _owner_reply_cursor_lock(logs_dir: Path) -> Iterator[None]:
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = logs_dir / "consumed-owner-replies.json.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        with suppress(OSError):
            os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class OwnerReplyStateError(SliceLeaseConflictError):
    """Raised when saved owner-reply state cannot prove which replies were already used."""


def _read_owner_reply_cursor_unlocked(logs_dir: Path) -> dict[str, Any]:
    cursor_path = logs_dir / "consumed-owner-replies.json"
    default_state: dict[str, Any] = {
        "issue_id": None,
        "consumed_comment_ids": set(),
        "active_claim": None,
        "claims": {},
    }
    if not os.path.lexists(cursor_path):
        return default_state
    try:
        payload = json.loads(cursor_path.read_text(encoding="utf-8"))
        cursor = {
            "issue_id": payload["issue_id"],
            "consumed_comment_ids": {str(cid) for cid in payload["consumed_comment_ids"]},
            "active_claim": dict(payload["active_claim"]) if payload["active_claim"] else None,
            "claims": {str(k): dict(v) for k, v in payload["claims"].items()},
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise OwnerReplyStateError(f"{cursor_path} is unreadable: {type(exc).__name__}") from None
    return cursor


def _answered_through(cursor: dict[str, Any]) -> str | None:
    """Return the creation time of the newest reply that was already used.

    Comment refs can be reissued, for example after a database restore. A provider
    timestamp cannot, so it is the guard against using one reply twice. Older files do
    not record it and hold ids that no longer match, so they stop automatic resume.
    """
    used = [cursor["claims"].get(cid) or {} for cid in cursor["consumed_comment_ids"]]
    active = cursor["active_claim"]
    if active is not None and int(active.get("resume_count") or 0) >= 1:
        used.append(active)
    try:
        stamps = [claim["reply_created_at"] for claim in used]
        if active is not None:
            parse_iso(active["reply_created_at"])
        return max(stamps, key=parse_iso, default=None)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise OwnerReplyStateError(
            "Saved owner replies predate the current format, so a used reply cannot be told "
            "from a new one. Run `stackos headless deliver` for this issue yourself"
        ) from None


def _write_owner_reply_cursor_unlocked(logs_dir: Path, cursor: dict[str, Any]) -> None:
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    cursor_path = logs_dir / "consumed-owner-replies.json"
    serializable = {
        "issue_id": cursor.get("issue_id"),
        "consumed_comment_ids": sorted(
            str(c) for c in cursor.get("consumed_comment_ids", set()) if c
        ),
        "active_claim": cursor.get("active_claim"),
        "claims": cursor.get("claims", {}),
    }
    with NamedTemporaryFile(
        "w", dir=logs_dir, prefix="consumed-replies.", suffix=".tmp", encoding="utf-8", delete=False
    ) as tmp:
        json.dump(serializable, tmp, indent=2, sort_keys=True)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(cursor_path)


def _read_owner_reply_cursor(logs_dir: Path) -> dict[str, Any]:
    if not logs_dir.is_dir():
        return {
            "issue_id": None,
            "consumed_comment_ids": set(),
            "active_claim": None,
            "claims": {},
        }
    with _owner_reply_cursor_lock(logs_dir):
        return _read_owner_reply_cursor_unlocked(logs_dir)


def _claim_owner_reply(
    logs_dir: Path,
    *,
    issue_id: str,
    comment_id: str,
    authorized_owner_id: str,
    reply_body: str,
    reply_created_at: str,
    lease_id: str,
    increment_resume: bool = False,
    holder_owns_slice_lease: bool = False,
) -> dict[str, Any]:
    if not lease_id or not lease_id.strip():
        raise ValueError("Owner-reply claim requires a non-empty lease_id")
    norm_issue = issue_id.strip().upper()
    with _owner_reply_cursor_lock(logs_dir):
        cursor = _read_owner_reply_cursor_unlocked(logs_dir)
        now_iso = _utc_now_iso()
        _answered_through(cursor)
        answered = _answered_through({**cursor, "active_claim": None})
        if comment_id in cursor["consumed_comment_ids"] or (
            answered is not None and parse_iso(reply_created_at) <= parse_iso(answered)
        ):
            raise SliceLeaseConflictError(
                f"Refusing duplicate replay of already-consumed owner reply {comment_id}"
            )
        active = cursor.get("active_claim")
        is_interrupted_reclaim = False
        if isinstance(active, dict):
            same_issue = str(active.get("issue_id") or "").upper() == norm_issue
            active_cid = active.get("comment_id")
            if (
                holder_owns_slice_lease
                and same_issue
                and isinstance(active_cid, str)
                and active_cid != comment_id
                and active.get("lease_id") != lease_id
            ):
                # Current caller holds the exclusive SliceLease; retire superseded dead-lease claim.
                cursor["consumed_comment_ids"] = set(cursor["consumed_comment_ids"]) | {active_cid}
                retired = dict(cursor["claims"].get(active_cid) or active)
                retired["status"] = "superseded"
                retired["completed_at"] = now_iso
                retired["updated_at"] = now_iso
                cursor["claims"][active_cid] = retired
                cursor["active_claim"] = None
            elif (
                active_cid != comment_id
                or not same_issue
                or str(active.get("authorized_owner_id") or "").casefold()
                != authorized_owner_id.strip().casefold()
            ):
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {norm_issue}: conflicting active owner claim "
                    f"{active_cid!r}"
                )
            else:
                is_interrupted_reclaim = active.get("lease_id") != lease_id
        prior = cursor["claims"].get(comment_id) or {}
        prior_resumes = int(prior.get("resume_count") or 0)
        bump = 1 if (increment_resume or is_interrupted_reclaim) else 0
        claim = {
            "issue_id": norm_issue,
            "comment_id": comment_id,
            "authorized_owner_id": authorized_owner_id,
            "reply_body": reply_body,
            "reply_created_at": reply_created_at,
            "status": "in_progress",
            "lease_id": lease_id,
            "resume_count": prior_resumes + bump,
            "claimed_at": prior.get("claimed_at") or now_iso,
            "updated_at": now_iso,
        }
        cursor["issue_id"] = norm_issue
        cursor["active_claim"] = claim
        cursor["claims"][comment_id] = claim
        _write_owner_reply_cursor_unlocked(logs_dir, cursor)
        return claim


def _release_unexecuted_owner_reply_claim(
    logs_dir: Path,
    *,
    comment_id: str,
    expected_lease_id: str,
) -> bool:
    if not comment_id or not expected_lease_id:
        return False
    with _owner_reply_cursor_lock(logs_dir):
        cursor = _read_owner_reply_cursor_unlocked(logs_dir)
        if comment_id in cursor["consumed_comment_ids"]:
            return False
        active = cursor.get("active_claim")
        if not isinstance(active, dict) or (
            active.get("comment_id") != comment_id or active.get("lease_id") != expected_lease_id
        ):
            return False
        prev_resumes = int(active.get("resume_count") or 0)
        if prev_resumes <= 0:
            cursor["active_claim"] = None
            cursor["claims"].pop(comment_id, None)
        else:
            restored = {
                **active,
                "resume_count": max(0, prev_resumes - 1),
                "updated_at": _utc_now_iso(),
            }
            cursor["active_claim"] = restored
            cursor["claims"][comment_id] = restored
        _write_owner_reply_cursor_unlocked(logs_dir, cursor)
        return True


def _complete_owner_reply_claim_unlocked(
    logs_dir: Path,
    cursor: dict[str, Any],
    *,
    issue_id: str,
    comment_id: str,
    expected_lease_id: str | None = None,
    terminal_status: str = "completed",
) -> bool:
    active = cursor.get("active_claim")
    existing_claim = cursor["claims"].get(comment_id)
    if expected_lease_id is not None:
        if isinstance(active, dict):
            if (
                active.get("comment_id") != comment_id
                or active.get("lease_id") != expected_lease_id
            ):
                return False
        elif not isinstance(existing_claim, dict) or (
            existing_claim.get("lease_id") != expected_lease_id
        ):
            return False
    now_iso = _utc_now_iso()
    cursor["issue_id"] = issue_id.strip().upper()
    cursor["consumed_comment_ids"] = set(cursor["consumed_comment_ids"]) | {comment_id}
    claim = dict(existing_claim or {})
    if claim:
        claim["status"] = terminal_status
        claim["completed_at"] = now_iso
        claim["updated_at"] = now_iso
        cursor["claims"][comment_id] = claim
    if isinstance(active, dict) and active.get("comment_id") == comment_id:
        cursor["active_claim"] = None
    _write_owner_reply_cursor_unlocked(logs_dir, cursor)
    return True


def _complete_owner_reply_claim(
    logs_dir: Path,
    *,
    issue_id: str,
    comment_id: str,
    expected_lease_id: str | None = None,
    terminal_status: str = "completed",
) -> bool:
    if not comment_id:
        return False
    with _owner_reply_cursor_lock(logs_dir):
        cursor = _read_owner_reply_cursor_unlocked(logs_dir)
        return _complete_owner_reply_claim_unlocked(
            logs_dir,
            cursor,
            issue_id=issue_id,
            comment_id=comment_id,
            expected_lease_id=expected_lease_id,
            terminal_status=terminal_status,
        )


def _write_parked_state(
    logs_dir: Path,
    *,
    issue_id: str,
    status: str,
    comment_id: str | None,
    reason: str,
    raw_artifacts: list[str] | None = None,
) -> None:
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "issue_id": issue_id,
        "status": status,
        "parked_at": _utc_now_iso(),
        "bot_comment_id": comment_id,
        "reason": reason,
        "raw_artifacts": raw_artifacts or [],
    }
    with NamedTemporaryFile(
        "w", dir=logs_dir, prefix="parked.", suffix=".tmp", encoding="utf-8", delete=False
    ) as tmp:
        json.dump(payload, tmp, indent=2, sort_keys=True)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(logs_dir / "parked.json")


def _parked_reply_to_resume(
    parked: dict[str, Any],
    run_logs_dir: Path,
    issue: dict[str, Any],
    tracker: ProjectTracker,
) -> dict[str, Any] | None:
    """Return `deliver_issue` arguments for an owner reply that can resume a parked issue."""
    cursor = _read_owner_reply_cursor(run_logs_dir)
    answered_through = _answered_through(cursor)
    authorized = tracker.authorized_owner_refs(issue)
    if not authorized:
        raise ValueError(
            "Nobody may answer for the owner. Assign the issue to a person other than the "
            "connected account, or list a user in owner_principal_refs. The connected "
            f"account is {tracker.viewer_ref()}"
        )
    active = cursor["active_claim"]
    if (
        active is not None
        and str(active.get("issue_id") or "").upper() == str(issue["identifier"]).upper()
        and int(active.get("resume_count") or 0) < 1
        and owner_hold_cleared(issue, tracker.policy.owner_label)
    ):
        # The last run stopped before it finished with this reply. Offer it once more.
        for comment in issue["comments"]["nodes"]:
            author = comment_author_ref(comment)
            if (
                comment.get("comment_ref") == active.get("comment_id")
                and author in authorized
                and author == active.get("authorized_owner_id")
            ):
                return {
                    "owner_reply": str(comment.get("body") or active.get("reply_body") or ""),
                    "owner_reply_id": comment["comment_ref"],
                    "owner_author_id": author,
                    "increment_claim_resume": True,
                }
    check = evaluate_parked_issue_resume(
        issue,
        parked_at_iso=str(parked["parked_at"]),
        owner_label=tracker.policy.owner_label,
        authorized_owner_refs=authorized,
        bot_comment_id=parked.get("bot_comment_id"),
        consumed_comment_ids=cursor["consumed_comment_ids"],
        answered_through_iso=answered_through,
    )
    if not check.ready_to_resume:
        return None
    return {
        "owner_reply": check.owner_reply_body,
        "owner_reply_id": check.owner_reply_id,
        "owner_author_id": check.owner_author_id,
        "increment_claim_resume": False,
    }


def watch_once(
    *,
    project_selector: str | None = None,
    queue_label: str | None = None,
    queue_state: str | None = None,
    owner_label: str | None = None,
    reviewer_mode: ReviewerMode = "single",
    settings: Settings | None = None,
    operation_call: OperationCall | None = None,
    deliver_fn: Callable[..., DeliverOutcome] = deliver_issue,
    cwd: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """Execute one deterministic poll cycle of `stackos headless watch`.

    Each project uses its own tracker policy. An explicit argument overrides the policy of
    every selected project, and an empty queue label or state removes that filter.
    """
    resolved_settings = settings if settings is not None else get_settings()
    lease_mgr = SliceLeaseManager(Path(resolved_settings.state_dir))
    reap = lease_mgr.reap_if_stale()
    snapshot = lease_mgr.inspect()
    if isinstance(snapshot.get("active_lease"), dict):
        return {
            "action": "busy",
            "active_lease": snapshot["active_lease"],
            "reaped": reap.reaped,
        }

    _, all_contracts = load_repo_contracts(
        project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
    )
    contracts = filter_contracts_by_project(all_contracts, project_selector)
    transport_blocked_issues: list[str] = []
    needs_attention: list[dict[str, str]] = []
    skipped: dict[int | None, TrackerError] = {}
    trackers: dict[int | None, ProjectTracker] = {}
    for project_id in dict.fromkeys(c.project_id for c in contracts.values()):
        try:
            trackers[project_id] = connect_tracker(
                project_id,
                settings=resolved_settings,
                call=operation_call,
                owner_label=owner_label,
                queue_label=queue_label,
                queue_state=queue_state,
            )
        except TrackerError as exc:
            skipped[project_id] = exc

    def tick(action: str, **details: Any) -> dict[str, Any]:
        return {
            "action": action,
            "reaped": reap.reaped,
            "parked_transport_blocked": transport_blocked_issues,
            "parked_needs_attention": needs_attention,
            "skipped_projects": [
                {"project_id": pid, "code": exc.code, "error": str(exc)}
                for pid, exc in skipped.items()
            ],
            **details,
        }

    def deliver(action: str, issue_id: str, project_id: int | None, **reply: Any) -> dict[str, Any]:
        try:
            outcome = deliver_fn(
                issue_id,
                project_selector=project_selector or str(project_id),
                reviewer_mode=reviewer_mode,
                owner_label=owner_label,
                settings=resolved_settings,
                operation_call=operation_call,
                cwd=cwd,
                home=home,
                **reply,
            )
        except SliceLeaseCorruptError:
            raise
        except SliceLeaseConflictError as exc:
            # Another delivery won the race after this tick's lease check. Poll again later.
            return tick("busy", issue_id=issue_id, reason=str(exc))
        return tick(action, issue_id=issue_id, outcome=outcome.to_dict())

    # 1. Check parked worktrees for an owner reply.
    for contract in contracts.values():
        tracker = trackers.get(contract.project_id)
        runs_root = contract.repo_path / ".stackos" / "runs"
        if tracker is None or not runs_root.is_dir():
            continue
        for parked_file in sorted(runs_root.glob("*/parked.json")):
            issue_id = parked_file.parent.name.upper()
            try:
                parked = json.loads(parked_file.read_text(encoding="utf-8"))
                parse_iso(parked["parked_at"])
                issue_id = str(parked.get("issue_id") or issue_id).upper()
                if parked.get("status") not in {"needs_owner", "review_transport_blocked"}:
                    raise ValueError(str(parked.get("reason") or parked.get("status")))
                if parked["status"] == "review_transport_blocked":
                    transport_blocked_issues.append(issue_id)
                issue = tracker.fetch_issue(issue_id)
                reply = _parked_reply_to_resume(parked, parked_file.parent, issue, tracker)
            except TrackerError as exc:
                if exc.code != "TRACKER_ISSUE_NOT_FOUND":
                    skipped[contract.project_id] = exc
                    del trackers[contract.project_id]
                    break
                needs_attention.append({"issue_id": issue_id, "reason": str(exc)})
                continue
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                OwnerReplyStateError,
            ) as exc:
                needs_attention.append({"issue_id": issue_id, "reason": str(exc)})
                continue
            if reply is not None:
                return deliver("resumed_parked", issue_id, contract.project_id, **reply)

    # 2. Poll each project's queue for new issues without the owner hold.
    for project_id, tracker in list(trackers.items()):
        try:
            candidates = tracker.queue_candidates()
        except TrackerError as exc:
            skipped[project_id] = exc
            continue
        own_contracts = {n: c for n, c in contracts.items() if c.project_id == project_id}
        for issue in candidates:
            issue_id = str(issue.get("identifier") or "").upper()
            try:
                contract = select_repo_contract_for_issue(own_contracts, issue)
            except ValueError:
                continue
            if (contract.repo_path / ".stackos" / "runs" / issue_id / "parked.json").is_file():
                continue
            return deliver("claimed_queue", issue_id, project_id)

    if skipped and len(skipped) == len({c.project_id for c in contracts.values()}):
        raise next(iter(skipped.values()))
    return tick("idle")


def run_watch_loop(
    *,
    interval_seconds: int = 60,
    once: bool = False,
    project_selector: str | None = None,
    queue_label: str | None = None,
    queue_state: str | None = None,
    owner_label: str | None = None,
    reviewer_mode: ReviewerMode = "single",
    on_tick: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Poll the tracker every `interval_seconds` (or run a single tick when `once=True`)."""
    sleep_s = max(5, interval_seconds)
    while True:
        tick = watch_once(
            project_selector=project_selector,
            queue_label=queue_label,
            queue_state=queue_state,
            owner_label=owner_label,
            reviewer_mode=reviewer_mode,
        )
        if on_tick is not None:
            on_tick(tick)
        if once:
            return tick
        time.sleep(sleep_s)
