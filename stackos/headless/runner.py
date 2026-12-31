"""End-to-end headless preflight, delivery runner, and Linear watch loop (Phase 5)."""

from __future__ import annotations

import fcntl
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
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
    _load_bounded_slice_module,
    filter_contracts_by_project,
    load_repo_contracts,
    select_repo_contract_for_issue,
)
from stackos.headless.jail import (
    DeterministicGateResult,
    check_write_scope,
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
from stackos.headless.linear_bus import (
    LinearBusError,
    LinearHeadlessClient,
    _authorized_owner_principals,
    _comment_author_principal,
    _comment_from_authorized_owner,
    evaluate_parked_issue_resume,
)
from stackos.headless.presets import PresetResolutionResult, VersionedPresetResolver
from stackos.headless.review import (
    ArbiterDecision,
    RawReviewerInvocation,
    ReviewerExecutionResult,
    ReviewerMode,
    arbitrate_reviews,
    execute_reviewer_with_fallback,
)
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


def _check_git_base(repo_path: Path, base_branch: str) -> dict[str, Any]:
    bs = _load_bounded_slice_module()
    if not (repo_path / ".git").exists():
        return {"ok": False, "error": f"{repo_path} is not a Git checkout"}
    env = bs.command_env()
    ref_proc = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/remotes/origin/{base_branch}"],
        cwd=repo_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if ref_proc.returncode != 0:
        ref_proc = subprocess.run(
            ["git", "rev-parse", "--verify", f"refs/heads/{base_branch}"],
            cwd=repo_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    if ref_proc.returncode != 0:
        return {
            "ok": False,
            "error": f"Base branch {base_branch!r} not found in {repo_path}",
        }
    status_proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    root_dirty = bool(status_proc.stdout.strip()) if status_proc.returncode == 0 else False
    return {
        "ok": True,
        "base_branch": base_branch,
        "base_sha": ref_proc.stdout.strip(),
        "root_checkout_dirty": root_dirty,
    }


def _check_github_cli_auth() -> dict[str, Any]:
    gh_bin = shutil.which("gh")
    if gh_bin:
        try:
            proc = subprocess.run(
                [gh_bin, "auth", "status"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                return {"ok": True, "provider": "gh"}
        except OSError:
            pass
    gemini_gh = Path.home() / ".local" / "bin" / "gemini-gh"
    gemini_tok = Path.home() / ".config" / "gemini-gh" / "token"
    if gemini_gh.is_file() and gemini_tok.is_file():
        return {"ok": True, "provider": "gemini-gh"}
    if os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN"):
        return {"ok": True, "provider": "env_token"}
    return {
        "ok": False,
        "provider": None,
        "error": "GitHub auth unavailable (run `gh auth login` or set GH_TOKEN)",
    }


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
    ok: bool
    repos_config_path: str
    lease_health: dict[str, Any]
    linear_auth: dict[str, Any]
    github_auth: dict[str, Any]
    repositories: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_preflight(
    *,
    project_selector: str | None = None,
    settings: Settings | None = None,
    skip_network: bool = False,
    linear_client: LinearHeadlessClient | None = None,
    preset_resolver: VersionedPresetResolver | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
) -> PreflightReport:
    """Validate canonical repos.yaml, preset resolution, git base, lease health, and auth."""
    resolved_settings = settings if settings is not None else get_settings()
    lease_mgr = SliceLeaseManager(Path(resolved_settings.state_dir))
    try:
        reap_outcome = lease_mgr.reap_if_stale()
        lease_snapshot = lease_mgr.inspect()
        lease_health: dict[str, Any] = {
            "ok": True,
            "store_path": str(lease_mgr.store_path),
            "active_lease": lease_snapshot.get("active_lease"),
            "reaped_stale_lease": reap_outcome.reaped,
            "reap_reason": reap_outcome.reason,
            "history_count": len(lease_snapshot.get("history") or []),
        }
    except SliceLeaseCorruptError as exc:
        lease_health = {
            "ok": False,
            "store_path": str(lease_mgr.store_path),
            "error": str(exc),
        }

    config_path, all_contracts = load_repo_contracts(
        project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
    )
    selected = filter_contracts_by_project(all_contracts, project_selector)
    resolver = preset_resolver or VersionedPresetResolver(settings=resolved_settings)

    repo_reports: list[dict[str, Any]] = []
    all_repos_ok = True
    for name, contract in selected.items():
        git_check = _check_git_base(contract.repo_path, contract.base_branch)
        preset_results: list[PresetResolutionResult] = resolver.resolve_contract_presets(contract)
        preset_hard_stops = [r for r in preset_results if r.hard_stop]
        repo_ok = bool(git_check["ok"]) and not preset_hard_stops
        if not repo_ok:
            all_repos_ok = False
        repo_reports.append(
            {
                "name": name,
                "repo_path": str(contract.repo_path),
                "project_id": contract.project_id,
                "project_slug": contract.project_slug,
                "workspace_binding_id": contract.workspace_binding_id,
                "base_branch": contract.base_branch,
                "gate_command": list(contract.gate_command) if contract.gate_command else None,
                "git": git_check,
                "presets": [asdict(r) | {"preset_payload": None} for r in preset_results],
                "ok": repo_ok,
            }
        )

    has_linear_key = bool(os.getenv("LINEAR_API_KEY", "").strip()) or linear_client is not None
    if not has_linear_key:
        linear_auth: dict[str, Any] = {
            "ok": False,
            "error": "LINEAR_API_KEY is not set",
        }
    elif skip_network and linear_client is None:
        linear_auth = {"ok": True, "mode": "env_present_offline"}
    else:
        try:
            client = linear_client or LinearHeadlessClient()
            viewer = client.verify_viewer()
            linear_auth = {
                "ok": True,
                "viewer_id": viewer.get("id"),
                "viewer_name": viewer.get("name"),
            }
        except LinearBusError as exc:
            linear_auth = {"ok": False, "error": str(exc)}

    gh_auth = {"ok": True, "mode": "skipped_offline"} if skip_network else _check_github_cli_auth()
    overall_ok = (
        all_repos_ok
        and bool(lease_health["ok"])
        and bool(linear_auth["ok"])
        and bool(gh_auth["ok"])
    )
    return PreflightReport(
        ok=overall_ok,
        repos_config_path=str(config_path),
        lease_health=lease_health,
        linear_auth=linear_auth,
        github_auth=gh_auth,
        repositories=repo_reports,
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
    """Assemble pre-computed issue + governance + Hoplon availability context pack."""
    comments = [
        {
            "id": c.get("id"),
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
    hoplon_bin = Path.home() / ".cargo" / "bin" / "hoplon"
    pack = {
        "generated_at": _utc_now_iso(),
        "issue": {
            "id": issue.get("id"),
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
            "hoplon_available": hoplon_bin.is_file(),
        },
    }
    pack_path = logs_dir / "context-pack.json"
    pack_path.write_text(json.dumps(pack, indent=2, sort_keys=True), encoding="utf-8")
    return pack_path


def _default_host_builder_runner(
    contract: RepoContract,
    worktree: Path,
    prompt_payload: dict[str, Any],
    *,
    execution_fence: HeadlessExecutionFence | None = None,
) -> dict[str, Any]:
    from stackos.host_mcp import run_agent
    from stackos.host_mcp.agent_execution import ManagedProcessControl
    from stackos.host_mcp.discovery import scrubbed_controller_secrets_scope
    from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope

    agents_cfg = contract.delivery_config.get("agents") or {}
    builder_cfg = agents_cfg.get("delivery_agent") or {}
    host_key = str(builder_cfg.get("host_key") or "codex")
    model = builder_cfg.get("model")
    effort = builder_cfg.get("model_reasoning_effort")
    instructions = str(
        builder_cfg.get("instructions")
        or (
            "Implement only the scoped Linear issue inside this isolated git worktree. "
            "Follow AGENTS.md, never run destructive git operations, never edit .codex/agents/*, "
            "and leave uncommitted/staged changes ready for deterministic proof."
        )
    )
    issue_key = str(prompt_payload.get("issue_id") or "HEADLESS").upper()
    fix_iter = int(prompt_payload.get("fix_iteration") or 0)
    scope = AgentExecutionScope(
        project_id=contract.project_id if (contract.project_id and contract.project_id > 0) else 1,
        task_key=f"headless:{issue_key}",
        ticket_key=issue_key,
        agent="delivery_agent",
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
                json.dumps(prompt_payload),
                _BUILDER_OUTPUT_SCHEMA,
                sandbox="workspace-write",
                model=str(model) if isinstance(model, str) else None,
                model_reasoning_effort=str(effort) if isinstance(effort, str) else None,
                execution_scope=scope if execution_fence is not None else None,
                launch_allowed=(
                    execution_fence.is_lease_held if execution_fence is not None else None
                ),
                on_process_started=_on_started if execution_fence is not None else None,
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
    execution_fence: HeadlessExecutionFence | None = None,
) -> list[tuple[str, Callable[[int], RawReviewerInvocation]]]:
    from stackos.headless.review import STRICT_REVIEW_OUTPUT_JSON_SCHEMA
    from stackos.host_mcp import run_agent
    from stackos.host_mcp.agent_execution import ManagedProcessControl
    from stackos.host_mcp.discovery import scrubbed_controller_secrets_scope
    from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope

    agents_cfg = contract.delivery_config.get("agents") or {}
    rev_cfg = agents_cfg.get("review_agent") or {}
    primary_host = str(rev_cfg.get("host_key") or "antigravity")
    primary_model = rev_cfg.get("model")
    base_instructions = str(
        rev_cfg.get("instructions")
        or (
            "Independently review the exact candidate diff and proof in read-only mode. "
            "Include the exact candidate_tree_sha in `tree` and report any P0/P1 defect "
            "with exact file and line evidence."
        )
    )
    strict_schema = STRICT_REVIEW_OUTPUT_JSON_SCHEMA
    issue_key = str(review_context.get("issue_id") or "HEADLESS").upper()

    specs: list[tuple[str, str, str | None]] = [
        (
            "carbon-high",
            primary_host,
            str(primary_model) if isinstance(primary_model, str) else None,
        )
    ]
    if reviewer_mode == "triad":
        specs.extend(
            [
                ("codex-reviewer", "codex", None),
                ("claude-reviewer", "claude-code", None),
            ]
        )

    callers: list[tuple[str, Callable[[int], RawReviewerInvocation]]] = []
    for rev_id, host_key, model in specs:

        def _make_call(
            rid: str = rev_id, hk: str = host_key, mdl: str | None = model
        ) -> Callable[[int], RawReviewerInvocation]:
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
                    agent=f"reviewer:{rid}",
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
                            base_instructions,
                            json.dumps(payload),
                            strict_schema,
                            sandbox="normal" if hk == "antigravity" else "read-only",
                            model=mdl,
                            execution_scope=scope if execution_fence is not None else None,
                            launch_allowed=(
                                execution_fence.is_lease_held
                                if execution_fence is not None
                                else None
                            ),
                            on_process_started=_on_started if execution_fence is not None else None,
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

        callers.append((rev_id, _make_call()))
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


def _resolve_pr_publisher() -> tuple[Literal["gh", "gemini-gh"], str]:
    gh_bin = shutil.which("gh")
    if gh_bin:
        with suppress(OSError):
            auth = subprocess.run(
                [gh_bin, "auth", "status"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if auth.returncode == 0:
                return "gh", gh_bin
    gemini_gh = Path.home() / ".local" / "bin" / "gemini-gh"
    if gemini_gh.is_file():
        return "gemini-gh", str(gemini_gh)
    if gh_bin:
        return "gh", gh_bin
    raise RuntimeError("Neither authenticated `gh` CLI nor `~/.local/bin/gemini-gh` is available")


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

    provider, cli_path = _resolve_pr_publisher()
    if provider == "gemini-gh":
        if bs.git(worktree, logs_dir, "rev-parse", f"refs/heads/{branch}") != head_sha:
            raise RuntimeError("Refusing gemini-gh push: branch tip moved after tree verification")
        with NamedTemporaryFile(
            "w", dir=logs_dir, prefix="pr-body-", suffix=".md", encoding="utf-8", delete=False
        ) as tmp:
            tmp.write(body)
            body_file = Path(tmp.name)
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "push-and-pr",
                    "--repo",
                    str(worktree),
                    "--base",
                    contract.base_branch,
                    "--head",
                    branch,
                    "--title",
                    title,
                    "--body-file",
                    str(body_file),
                    "--draft",
                ],
                cwd=worktree,
                capture_output=True,
                text=True,
                timeout=90,
                check=True,
            )
        finally:
            body_file.unlink(missing_ok=True)
        stripped_out = proc.stdout.strip()
        if stripped_out.startswith("{"):
            with suppress(ValueError):
                out_json = json.loads(stripped_out)
                if (
                    isinstance(out_json, dict)
                    and isinstance(out_json.get("head_sha"), str)
                    and out_json["head_sha"] != head_sha
                ):
                    raise RuntimeError(
                        f"gemini-gh pushed unverified SHA {out_json['head_sha']} != {head_sha}"
                    )
        parsed_url = _extract_url_from_output(proc.stdout)
        if parsed_url:
            return parsed_url
        raise RuntimeError("Draft PR created via gemini-gh, but GitHub URL could not be parsed")

    bs.git(worktree, logs_dir, "push", "-u", "origin", f"{head_sha}:refs/heads/{branch}")
    view_proc = subprocess.run(
        [cli_path, "pr", "view", branch, "--json", "url"],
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
            cli_path,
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
    owner_label: str = "needs-owner",
    increment_claim_resume: bool = False,
    settings: Settings | None = None,
    linear_client: LinearHeadlessClient | None = None,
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
    linear = linear_client or LinearHeadlessClient()
    issue = linear.fetch_issue(issue_identifier)
    issue_key = str(issue["identifier"]).upper()

    _, all_contracts = load_repo_contracts(
        project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
    )
    scoped_contracts = filter_contracts_by_project(all_contracts, project_selector)
    contract = select_repo_contract_for_issue(scoped_contracts, issue)

    resolver = preset_resolver or VersionedPresetResolver(settings=resolved_settings)
    preset_checks = resolver.resolve_contract_presets(contract)
    hard_stops = [p for p in preset_checks if p.hard_stop]
    if hard_stops:
        raise RuntimeError(
            f"Preset preflight hard-stopped for {contract.name}: "
            + "; ".join(f"{p.code} ({p.message})" for p in hard_stops)
        )

    effective_gate = gate_command_override or contract.gate_command
    if not effective_gate:
        raise RuntimeError(
            f"No deterministic gate command configured or detected for {contract.name}. "
            "Supply --gate-cmd or optional gateCommand in canonical repos.yaml."
        )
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

        if owner_reply_id is not None and not dry_run:
            refreshed_issue = linear.fetch_issue(issue_key)
            live_labels = {
                str(lbl.get("name") or "").strip().casefold()
                for lbl in (refreshed_issue.get("labels") or {}).get("nodes", [])
                if isinstance(lbl, dict)
            }
            if owner_label.strip().casefold() in live_labels:
                lease_final_status = "parked"
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {issue_key}: label {owner_label!r} re-appeared"
                )
            authorized_principals = _authorized_owner_principals(refreshed_issue)
            matched_comments = [
                c
                for c in (refreshed_issue.get("comments") or {}).get("nodes", [])
                if isinstance(c, dict) and str(c.get("id") or "") == owner_reply_id
            ]
            if not matched_comments or not _comment_from_authorized_owner(
                matched_comments[-1], authorized_principals
            ):
                lease_final_status = "parked"
                raise SliceLeaseConflictError(
                    f"Refusing parked resume for {issue_key}: comment {owner_reply_id!r} "
                    "is missing or not from an authorized owner"
                )
            verified_author_id = _comment_author_principal(matched_comments[-1])
            if not verified_author_id or (
                owner_author_id is not None
                and verified_author_id.casefold() != owner_author_id.strip().casefold()
            ):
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
        if baseline_snapshot_path.is_file():
            baseline_control_snapshot = json.loads(
                baseline_snapshot_path.read_text(encoding="utf-8")
            )
        else:
            baseline_control_snapshot = snapshot_protected_control_state(worktree)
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

        with LeaseHeartbeatMonitor(
            lease_mgr,
            lease.leaseId,
            interval_seconds=heartbeat_interval_seconds,
            on_lease_lost=execution_fence.fence_lost_lease,
        ) as hb:
            linear.transition_issue_state(issue, "In Progress")
            run_builder = builder_fn or (
                lambda c, wt, pp: _default_host_builder_runner(
                    c, wt, pp, execution_fence=execution_fence
                )
            )
            make_reviewers = reviewer_factory or (
                lambda c, wt, rm, rc: _default_host_reviewer_factory(
                    c, wt, rm, rc, execution_fence=execution_fence
                )
            )
            publish = publish_fn or _publish_draft_pr

            feedback: dict[str, Any] | None = None
            last_gate: DeterministicGateResult | None = None
            last_arbiter: ArbiterDecision | None = None

            for fix_iter in range(max_fix_iterations + 1):
                hb.set_phase(f"build_iter_{fix_iter}")
                builder_prompt = {
                    "issue_id": issue_key,
                    "context_pack_path": str(context_pack_path),
                    "base_sha": base_sha,
                    "fix_iteration": fix_iter,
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
                            "then remove `needs-owner`."
                        )
                    )
                    blocked = str(builder_res.get("summary") or "Builder reported blocked status")
                    comment_id, _ = linear.escalate_needs_owner(
                        issue,
                        question=question,
                        recommendation=rec,
                        blocked_step=f"build (iteration {fix_iter}): {blocked}",
                    )
                    _write_parked_state(
                        logs_dir,
                        issue_id=issue_key,
                        status="needs_owner",
                        comment_id=comment_id,
                        reason=blocked,
                        expected_lease_id=lease.leaseId,
                    )
                    lease_final_status = "escalated"
                    return DeliverOutcome(
                        issue_id=issue_key,
                        status="escalated_needs_owner",
                        worktree_path=str(worktree),
                        logs_dir=str(logs_dir),
                        comment_id=comment_id,
                        fix_iterations_used=fix_iter,
                        reason=blocked,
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
                    execution_fence=execution_fence,
                )
                # Write-scope or protected-file jail violations escalate immediately.
                if not last_gate.write_scope.ok:
                    reason = last_gate.write_scope.reason or "Write-scope jail violation"
                    comment_id, _ = linear.escalate_needs_owner(
                        issue,
                        question=(
                            f"Authorize out-of-scope file edits for {issue_key} "
                            "or keep write scope strict?"
                        ),
                        recommendation=(
                            "Revert unauthorized edits or widen allowedWriteGlobs explicitly."
                        ),
                        blocked_step=f"write-scope-jail: {reason}",
                    )
                    _write_parked_state(
                        logs_dir,
                        issue_id=issue_key,
                        status="needs_owner",
                        comment_id=comment_id,
                        reason=reason,
                        expected_lease_id=lease.leaseId,
                    )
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

                if not last_gate.ok:
                    if fix_iter < max_fix_iterations:
                        feedback = {
                            "kind": "deterministic_gate_failed",
                            "reason": last_gate.reason,
                            "log_path": last_gate.log_path,
                        }
                        continue
                    reason = last_gate.reason or "Deterministic proof gate failed"
                    comment_id, _ = linear.escalate_needs_owner(
                        issue,
                        question=(
                            f"How should {issue_key} resolve deterministic proof failure "
                            f"after {fix_iter + 1} pass(es)?"
                        ),
                        recommendation=(
                            f"Inspect {last_gate.log_path} in the preserved worktree "
                            "and reply after clearing `needs-owner`."
                        ),
                        blocked_step=f"deterministic-gate: {reason}",
                    )
                    _write_parked_state(
                        logs_dir,
                        issue_id=issue_key,
                        status="needs_owner",
                        comment_id=comment_id,
                        reason=reason,
                        expected_lease_id=lease.leaseId,
                    )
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
                    deterministic_gate_green=True,
                    fix_iteration=fix_iter,
                    max_fix_iterations=max_fix_iterations,
                )
                (logs_dir / f"arbiter-iter-{fix_iter}.json").write_text(
                    json.dumps(last_arbiter.to_dict(), indent=2, sort_keys=True),
                    encoding="utf-8",
                )

                if last_arbiter.decision == "PARKED":
                    _write_parked_state(
                        logs_dir,
                        issue_id=issue_key,
                        status=last_arbiter.park_status or "review_transport_blocked",
                        comment_id=None,
                        reason=last_arbiter.reason,
                        raw_artifacts=list(last_arbiter.raw_artifact_paths),
                        expected_lease_id=lease.leaseId,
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
                    comment_id, _ = linear.escalate_needs_owner(
                        issue,
                        question=(
                            f"Reviewer remained BLOCK after {fix_iter + 1} pass(es) "
                            f"({top_finding}). How should we proceed?"
                        ),
                        recommendation=(
                            "Provide architectural direction in a Linear comment "
                            "and remove `needs-owner` to resume this worktree."
                        ),
                        blocked_step=f"review-arbiter: {last_arbiter.reason}",
                    )
                    _write_parked_state(
                        logs_dir,
                        issue_id=issue_key,
                        status="needs_owner",
                        comment_id=comment_id,
                        reason=last_arbiter.reason,
                        expected_lease_id=lease.leaseId,
                    )
                    lease_final_status = "escalated"
                    return DeliverOutcome(
                        issue_id=issue_key,
                        status="escalated_needs_owner",
                        worktree_path=str(worktree),
                        logs_dir=str(logs_dir),
                        comment_id=comment_id,
                        fix_iterations_used=fix_iter,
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
                pr_url = publish(
                    worktree,
                    logs_dir,
                    contract,
                    issue,
                    **pub_kwargs,
                )
                if owner_reply_id is not None:
                    _complete_owner_reply_claim(
                        logs_dir,
                        issue_id=issue_key,
                        comment_id=owner_reply_id,
                        expected_lease_id=lease.leaseId,
                    )
                (logs_dir / "parked.json").unlink(missing_ok=True)
                linear.transition_issue_state(issue, "In Review")
                quorum_note = (
                    " (2-of-3 degraded quorum logged for audit)"
                    if last_arbiter.degraded_quorum
                    else ""
                )
                comment_id = linear.post_comment(
                    str(issue["id"]),
                    (
                        "Verified candidate passed deterministic proof and "
                        f"independent review{quorum_note}.\nDraft PR opened: {pr_url}"
                    ),
                )
                lease_final_status = "completed"
                lease_summary = {"pr_url": pr_url, "degraded_quorum": last_arbiter.degraded_quorum}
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


def _read_owner_reply_cursor_unlocked(logs_dir: Path) -> dict[str, Any]:
    cursor_path = logs_dir / "consumed-owner-replies.json"
    default_state: dict[str, Any] = {
        "issue_id": None,
        "consumed_comment_ids": set(),
        "active_claim": None,
        "claims": {},
    }
    if not cursor_path.is_file():
        return default_state
    try:
        payload = json.loads(cursor_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state
    if not isinstance(payload, dict):
        return default_state
    raw_consumed = payload.get("consumed_comment_ids")
    consumed_set = (
        {str(cid) for cid in raw_consumed if cid} if isinstance(raw_consumed, list) else set()
    )
    raw_active = payload.get("active_claim")
    active_claim = dict(raw_active) if isinstance(raw_active, dict) else None
    raw_claims = payload.get("claims")
    claims = (
        {str(k): dict(v) for k, v in raw_claims.items() if isinstance(v, dict)}
        if isinstance(raw_claims, dict)
        else {}
    )
    return {
        "issue_id": payload.get("issue_id"),
        "consumed_comment_ids": consumed_set,
        "active_claim": active_claim,
        "claims": claims,
    }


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


def _read_consumed_owner_reply_ids(logs_dir: Path) -> set[str]:
    consumed: set[str] = _read_owner_reply_cursor(logs_dir)["consumed_comment_ids"]
    return consumed


def _claim_owner_reply(
    logs_dir: Path,
    *,
    issue_id: str,
    comment_id: str,
    authorized_owner_id: str,
    reply_body: str,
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
        if comment_id in cursor["consumed_comment_ids"]:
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
    expected_lease_id: str | None = None,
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
    with _owner_reply_cursor_lock(logs_dir):
        cursor = _read_owner_reply_cursor_unlocked(logs_dir)
        active = cursor.get("active_claim")
        if isinstance(active, dict) and isinstance(active.get("comment_id"), str):
            _complete_owner_reply_claim_unlocked(
                logs_dir,
                cursor,
                issue_id=issue_id,
                comment_id=str(active["comment_id"]),
                expected_lease_id=expected_lease_id,
            )


def watch_once(
    *,
    project_selector: str | None = None,
    queue_label: str | None = "stackos",
    queue_state: str | None = "Todo",
    owner_label: str = "needs-owner",
    reviewer_mode: ReviewerMode = "single",
    settings: Settings | None = None,
    linear_client: LinearHeadlessClient | None = None,
    deliver_fn: Callable[..., DeliverOutcome] = deliver_issue,
    cwd: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """Execute one deterministic poll cycle of `stackos headless watch`."""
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

    linear = linear_client or LinearHeadlessClient()
    _, all_contracts = load_repo_contracts(
        project_selector=project_selector, settings=resolved_settings, cwd=cwd, home=home
    )
    contracts = filter_contracts_by_project(all_contracts, project_selector)
    transport_blocked_issues: list[str] = []

    # 1. Check parked worktrees (`needs_owner` or `review_transport_blocked`) for owner reply.
    for contract in contracts.values():
        runs_root = contract.repo_path / ".stackos" / "runs"
        if not runs_root.is_dir():
            continue
        for parked_file in sorted(runs_root.glob("*/parked.json")):
            try:
                parked = json.loads(parked_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(parked, dict):
                continue
            parked_status = parked.get("status")
            if parked_status not in {"needs_owner", "review_transport_blocked"}:
                continue
            issue_id = str(parked.get("issue_id") or parked_file.parent.name).upper()
            if parked_status == "review_transport_blocked":
                transport_blocked_issues.append(issue_id)
            parked_at = str(parked.get("parked_at") or "")
            if not parked_at:
                continue
            run_logs_dir = parked_file.parent
            cursor = _read_owner_reply_cursor(run_logs_dir)
            consumed_ids: set[str] = set(cursor["consumed_comment_ids"])
            active_claim = cursor.get("active_claim")
            live_issue = linear.fetch_issue(issue_id)

            target_reply_id: str | None = None
            target_author_id: str | None = None
            target_reply_body: str | None = None
            resuming_active_claim = False

            if isinstance(active_claim, dict) and (
                str(active_claim.get("issue_id") or "").upper() == issue_id
                and isinstance(active_claim.get("comment_id"), str)
                and active_claim["comment_id"] not in consumed_ids
            ):
                live_lease = lease_mgr.inspect().get("active_lease")
                if isinstance(live_lease, dict):
                    return {
                        "action": "busy",
                        "active_lease": live_lease,
                        "reaped": reap.reaped,
                    }
                claim_cid = str(active_claim["comment_id"])
                if int(active_claim.get("resume_count") or 0) >= 1:
                    consumed_ids.add(claim_cid)
                else:
                    # Interrupted claim exists on a vacant lease: verify labels + authorized owner.
                    live_labels = {
                        str(lbl.get("name") or "").strip().casefold()
                        for lbl in (live_issue.get("labels") or {}).get("nodes", [])
                        if isinstance(lbl, dict)
                    }
                    if owner_label.strip().casefold() not in live_labels:
                        claim_owner = str(active_claim.get("authorized_owner_id") or "").strip()
                        principals = _authorized_owner_principals(live_issue)
                        matched = [
                            c
                            for c in (live_issue.get("comments") or {}).get("nodes", [])
                            if isinstance(c, dict) and str(c.get("id") or "") == claim_cid
                        ]
                        if (
                            matched
                            and claim_owner
                            and _comment_from_authorized_owner(matched[-1], principals)
                            and (_comment_author_principal(matched[-1]) or "").casefold()
                            == claim_owner.casefold()
                        ):
                            target_reply_id = claim_cid
                            target_author_id = claim_owner
                            target_reply_body = str(
                                matched[-1].get("body") or active_claim.get("reply_body") or ""
                            )
                            resuming_active_claim = True
                    else:
                        consumed_ids.add(claim_cid)

            if target_reply_id is None:
                resume_check = evaluate_parked_issue_resume(
                    live_issue,
                    parked_at_iso=parked_at,
                    owner_label=owner_label,
                    bot_comment_id=parked.get("bot_comment_id"),
                    consumed_comment_ids=consumed_ids,
                )
                if resume_check.ready_to_resume:
                    target_reply_id = resume_check.owner_reply_id
                    target_author_id = resume_check.owner_author_id
                    target_reply_body = resume_check.owner_reply_body

            if target_reply_id is not None and target_author_id is not None:
                resume_kwargs: dict[str, Any] = {
                    "project_selector": project_selector,
                    "reviewer_mode": reviewer_mode,
                    "owner_reply": target_reply_body,
                    "settings": resolved_settings,
                    "linear_client": linear,
                    "cwd": cwd,
                    "home": home,
                }
                sig = inspect.signature(deliver_fn)
                accepts_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
                if accepts_var_kw or "owner_reply_id" in sig.parameters:
                    resume_kwargs["owner_reply_id"] = target_reply_id
                if accepts_var_kw or "owner_author_id" in sig.parameters:
                    resume_kwargs["owner_author_id"] = target_author_id
                if accepts_var_kw or "owner_label" in sig.parameters:
                    resume_kwargs["owner_label"] = owner_label
                if accepts_var_kw or "increment_claim_resume" in sig.parameters:
                    resume_kwargs["increment_claim_resume"] = resuming_active_claim
                outcome = deliver_fn(issue_id, **resume_kwargs)
                if (
                    outcome.status != "dry_run_ready"
                    and target_reply_id not in _read_consumed_owner_reply_ids(run_logs_dir)
                ):
                    # Support custom deliver_fn stubs in tests while still gating cursor mutation
                    # strictly behind an acquired SliceLease + matching leaseId.
                    stub_lease = lease_mgr.acquire(
                        issue_id=issue_id,
                        worktree_path=contract.repo_path / ".worktrees" / issue_id,
                        project_id=contract.project_id,
                        repo_path=contract.repo_path,
                        phase="stub_cursor_commit",
                    )
                    try:
                        _claim_owner_reply(
                            run_logs_dir,
                            issue_id=issue_id,
                            comment_id=target_reply_id,
                            authorized_owner_id=target_author_id,
                            reply_body=target_reply_body or "",
                            lease_id=stub_lease.leaseId,
                            increment_resume=resuming_active_claim,
                            holder_owns_slice_lease=True,
                        )
                        _complete_owner_reply_claim(
                            run_logs_dir,
                            issue_id=issue_id,
                            comment_id=target_reply_id,
                            expected_lease_id=stub_lease.leaseId,
                        )
                    finally:
                        lease_mgr.release(
                            stub_lease.leaseId,
                            final_status="completed",
                            summary={"outcome": outcome.status},
                        )
                return {
                    "action": "resumed_parked",
                    "issue_id": issue_id,
                    "reaped": reap.reaped,
                    "parked_transport_blocked": transport_blocked_issues,
                    "outcome": outcome.to_dict(),
                }

    # 2. Poll Linear queue for eligible new tickets without `needs-owner`.
    candidates = linear.list_queue_candidates(
        queue_label=queue_label,
        queue_state=queue_state,
        owner_label=owner_label,
    )
    for issue in candidates:
        issue_id = str(issue.get("identifier") or "").upper()
        try:
            contract = select_repo_contract_for_issue(contracts, issue)
        except ValueError:
            continue
        parked_marker = contract.repo_path / ".stackos" / "runs" / issue_id / "parked.json"
        if parked_marker.is_file():
            continue
        outcome = deliver_fn(
            issue_id,
            project_selector=project_selector,
            reviewer_mode=reviewer_mode,
            settings=resolved_settings,
            linear_client=linear,
            cwd=cwd,
            home=home,
        )
        return {
            "action": "claimed_queue",
            "issue_id": issue_id,
            "reaped": reap.reaped,
            "parked_transport_blocked": transport_blocked_issues,
            "outcome": outcome.to_dict(),
        }

    return {
        "action": "idle",
        "reaped": reap.reaped,
        "parked_transport_blocked": transport_blocked_issues,
    }


def run_watch_loop(
    *,
    interval_seconds: int = 60,
    once: bool = False,
    project_selector: str | None = None,
    queue_label: str | None = "stackos",
    queue_state: str | None = "Todo",
    owner_label: str = "needs-owner",
    reviewer_mode: ReviewerMode = "single",
    on_tick: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Continuously poll Linear every `interval_seconds` (or run a single tick when `once=True`)."""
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
