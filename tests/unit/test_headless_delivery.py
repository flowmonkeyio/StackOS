"""Deterministic unit tests for StackOS Native Headless Delivery Runner & Lease Hardening."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlmodel import Session, SQLModel, create_engine
from typer.testing import CliRunner

from plugins.engineering.scripts.bounded_slice import load_repos
from stackos.cli import app
from stackos.config import Settings
from stackos.db.models import (
    Project,
    ProjectSetupReceipt,
    TaskTracker,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
    WorkspaceBinding,
)
from stackos.headless.config import (
    RepoPresetPin,
    filter_contracts_by_project,
    load_repo_contracts,
    select_repo_contract_for_issue,
)
from stackos.headless.jail import (
    check_write_scope,
    path_matches_any_glob,
    run_deterministic_gate,
)
from stackos.headless.lease import (
    LeaseHeartbeatMonitor,
    SliceLeaseConflictError,
    SliceLeaseManager,
)
from stackos.headless.linear_bus import LinearHeadlessClient
from stackos.headless.presets import VersionedPresetResolver
from stackos.headless.review import (
    RawReviewerInvocation,
    arbitrate_reviews,
    execute_reviewer_with_fallback,
    extract_strict_review_verdict,
    validate_review_verdict_dict,
)
from stackos.headless.runner import _publish_draft_pr, deliver_issue, watch_once
from stackos.host_mcp.adapters.antigravity_execution import (
    decode_result,
    extract_terminal_response_text,
)
from stackos.repositories.base import ValidationError
from stackos.task_delivery import _headless_lease_conflicts, _require_delivery_directory

_GH_HOST = "github" + ".com"


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "StackOS Test",
        "GIT_AUTHOR_EMAIL": "test@example.org",
        "GIT_COMMITTER_NAME": "StackOS Test",
        "GIT_COMMITTER_EMAIL": "test@example.org",
    }
    return subprocess.check_output(["git", *args], cwd=cwd, env=env, text=True).strip()


def _init_repo_with_origin(
    root: Path,
    name: str,
    *,
    delivery_toml_name: str,
    delivery_pin_line: str,
    reviewer_toml_name: str,
    reviewer_pin_line: str,
    stackos_md: str | None = None,
) -> Path:
    bare = root / f"{name}-origin.git"
    repo = root / name
    _git(root, "init", "--bare", "-b", "main", str(bare))
    _git(root, "init", "-b", "main", str(repo))
    _git(repo, "remote", "add", "origin", str(bare))

    agents_dir = repo / ".codex" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / delivery_toml_name).write_text(
        f'name = "delivery"\ndeveloper_instructions = """\n{delivery_pin_line}\n"""\n',
        encoding="utf-8",
    )
    (agents_dir / reviewer_toml_name).write_text(
        f'name = "delivery_reviewer"\ndeveloper_instructions = """\n{reviewer_pin_line}\n"""\n',
        encoding="utf-8",
    )
    if stackos_md is not None:
        doc = repo / "docs" / "system" / "STACKOS.md"
        doc.parent.mkdir(parents=True)
        doc.write_text(stackos_md, encoding="utf-8")

    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "push", "origin", "main")
    return repo


# ---------------------------------------------------------------------------
# 1. Canonical `repos.yaml` Binding Test (Projects 17 & 18, Zero Duplicate YAML)
# ---------------------------------------------------------------------------


def test_canonical_repos_yaml_binding_projects_17_and_18(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STACKOS_REPOS_FILE", raising=False)

    mybrickstack_repo = _init_repo_with_origin(
        tmp_path,
        "myBrickStack",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    formabrick_repo = _init_repo_with_origin(
        tmp_path,
        "FormABrick",
        delivery_toml_name="formabrick-delivery.toml",
        delivery_pin_line=(
            "StackOS source stackos.sdlc.delivery v0.7.34, "
            "SHA-256 d773f076de638e09a76233a949a817f7d8a2aa0fcff24ca50aea83982a47ef46."
        ),
        reviewer_toml_name="formabrick-delivery-reviewer.toml",
        reviewer_pin_line=(
            "StackOS source stackos.sdlc.delivery-reviewer v0.6.36, "
            "SHA-256 61f2f9b388325c348bced8627aa871b4795e034e8d0e4127bc0e1945cd3084f6."
        ),
        stackos_md=(
            "Required main skill preset `stackos.sdlc.delivery-orchestrator` v0.8.46.\n"
            "| [delivery](../../.codex/agents/formabrick-delivery.toml) | required | "
            "`stackos.sdlc.delivery` 0.7.34 | verify-delivery |\n"
        ),
    )

    canonical_yaml = tmp_path / ".config" / "stackos" / "repos.yaml"
    canonical_yaml.parent.mkdir(parents=True)
    canonical_yaml.write_text(
        f'repos:\n  FormABrick: "{formabrick_repo}"\n  myBrickStack: "{mybrickstack_repo}"\n',
        encoding="utf-8",
    )

    raw_map = load_repos()
    assert raw_map["myBrickStack"].resolve() == mybrickstack_repo.resolve()
    assert raw_map["FormABrick"].resolve() == formabrick_repo.resolve()

    db_path = tmp_path / "stackos.db"
    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        p17 = Project(
            id=17,
            slug="mybrickstack",
            name="myBrickStack",
            domain="mybrickstack.local",
            locale="en-US",
            is_active=True,
            primary_workspace_binding_id=17,
        )
        p18 = Project(
            id=18,
            slug="formabrick",
            name="Formabrick",
            domain="formabrick.local",
            locale="en-US",
            is_active=True,
            primary_workspace_binding_id=48,
        )
        wb17 = WorkspaceBinding(
            id=17,
            project_id=17,
            repo_fingerprint="path:17",
            git_remote_url=f"git@{_GH_HOST}:justguy/myBrickStack.git",
            normalized_repo_name="myBrickStack",
            last_known_root=str(mybrickstack_repo),
        )
        wb48 = WorkspaceBinding(
            id=48,
            project_id=18,
            repo_fingerprint="path:48",
            git_remote_url=f"git@{_GH_HOST}:justguy/FormABrick.git",
            normalized_repo_name="FormABrick",
            last_known_root=str(formabrick_repo),
        )
        tt17 = TaskTracker(
            project_id=17,
            key="default",
            name="Project task tracker",
            config_json={"delivery": {"agents": {"delivery_agent": {"host_key": "codex"}}}},
        )
        session.add_all([p17, p18, wb17, wb48, tt17])
        session.commit()

        cfg_path, contracts = load_repo_contracts(session=session, home=tmp_path)

    assert cfg_path == canonical_yaml
    c17 = contracts["myBrickStack"]
    c18 = contracts["FormABrick"]
    assert c17.project_id == 17
    assert c17.project_slug == "mybrickstack"
    assert c17.workspace_binding_id == 17
    assert c17.preset_pins["stackos.sdlc.delivery"].version == "0.7.35"
    assert c17.preset_pins["stackos.sdlc.delivery-reviewer"].version == "0.6.36"

    assert c18.project_id == 18
    assert c18.project_slug == "formabrick"
    assert c18.workspace_binding_id == 48
    assert c18.preset_pins["stackos.sdlc.delivery"].version == "0.7.34"
    assert c18.preset_pins["stackos.sdlc.delivery-orchestrator"].version == "0.8.46"

    assert list(filter_contracts_by_project(contracts, "17")) == ["myBrickStack"]
    assert list(filter_contracts_by_project(contracts, "formabrick")) == ["FormABrick"]

    routed = select_repo_contract_for_issue(
        contracts,
        {
            "identifier": "MYB-325",
            "description": "Fix cart filter",
            "project": {"name": "myBrickStack"},
            "team": {"name": "MYB"},
        },
    )
    assert routed.project_id == 17

    canonical_yaml.write_text(
        "repos:\n"
        f'  myBrickStack:\n    path: "{mybrickstack_repo}"\n'
        '    gateCommand: ["pytest", "-q"]\n'
        '    allowedWriteGlobs: ["src/**"]\n'
        f'  FormABrick: "{formabrick_repo}"\n',
        encoding="utf-8",
    )
    assert load_repos()["myBrickStack"].resolve() == mybrickstack_repo.resolve()
    _, extended_contracts = load_repo_contracts(
        home=tmp_path,
        settings=Settings(data_dir=tmp_path, state_dir=tmp_path),
    )
    assert extended_contracts["myBrickStack"].gate_command == ("pytest", "-q")
    assert extended_contracts["myBrickStack"].allowed_write_globs == ("src/**",)
    engine.dispose()


# ---------------------------------------------------------------------------
# 2. Stale PID / Post-Sleep Lease Reaper Test (Phase 2)
# ---------------------------------------------------------------------------


def test_stale_pid_and_post_sleep_lease_reaper(tmp_path: Path) -> None:
    repo = _init_repo_with_origin(
        tmp_path,
        "slice-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    worktree = repo / ".worktrees" / "MYB-271"
    _git(repo, "worktree", "add", "-b", "stackos/MYB-271", str(worktree), "main")
    (worktree / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    expected_head = _git(worktree, "rev-parse", "HEAD")

    clock = [datetime(2026, 12, 30, 6, 0, 0, tzinfo=UTC)]
    live_pids: set[int] = {os.getpid()}

    mgr = SliceLeaseManager(
        tmp_path / "state",
        stale_threshold_ms=120_000,
        wake_grace_seconds=0.01,
        hostname="macbook.local",
        now_fn=lambda: clock[0],
        pid_alive_fn=lambda pid, _sig: pid in live_pids,
    )

    dead_pid = 999_999_123
    live_pids.add(dead_pid)
    orphan_lease = mgr.acquire(
        issue_id="MYB-271",
        worktree_path=worktree,
        project_id=17,
        repo_path=repo,
        pid=dead_pid,
    )
    assert orphan_lease.pid == dead_pid

    live_pids.remove(dead_pid)
    clock[0] = clock[0] + timedelta(hours=3)

    reap_res = mgr.reap_if_stale()
    assert reap_res.reaped is True
    assert reap_res.interrupted_receipt is not None
    assert reap_res.interrupted_receipt["status"] == "interrupted"
    assert reap_res.interrupted_receipt["issueId"] == "MYB-271"
    assert reap_res.interrupted_receipt["worktreeHeadSha"] == expected_head
    assert "M src/app.py" in (reap_res.interrupted_receipt["worktreeGitStatus"] or "")
    assert worktree.is_dir()
    assert (worktree / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n"

    persisted = mgr.inspect()
    assert persisted["active_lease"] is None
    assert len(persisted["history"]) == 1
    assert persisted["history"][0]["status"] == "interrupted"
    wt_receipts = json.loads(
        (repo / ".stackos" / "runs" / "MYB-271" / "lease-receipts.json").read_text(encoding="utf-8")
    )
    assert wt_receipts[0]["status"] == "interrupted"
    assert wt_receipts[0]["worktreeHeadSha"] == expected_head

    live_lease = mgr.acquire(
        issue_id="MYB-256",
        worktree_path=worktree,
        project_id=17,
        repo_path=repo,
        pid=os.getpid(),
    )

    clock[0] = clock[0] + timedelta(minutes=10)
    wake_reap = mgr.reap_if_stale()
    assert wake_reap.reaped is False
    assert wake_reap.reason == "live_pid_wake_grace"
    with pytest.raises(SliceLeaseConflictError):
        mgr.acquire(issue_id="MYB-325", worktree_path=worktree, pid=os.getpid())

    prev_hb = mgr.inspect()["active_lease"]["heartbeatAt"]
    clock[0] = clock[0] + timedelta(seconds=15)
    with LeaseHeartbeatMonitor(mgr, live_lease.leaseId, interval_seconds=0.02) as hb:
        hb.set_phase("review")
    updated_active = mgr.inspect()["active_lease"]
    assert updated_active["heartbeatAt"] != prev_hb
    assert updated_active["phase"] == "review"

    mgr.release(live_lease.leaseId, final_status="completed")
    assert len(mgr.inspect()["history"]) == 2


# ---------------------------------------------------------------------------
# 3. Structured-Output Fallback & Arbiter Gate Test (Phase 3)
# ---------------------------------------------------------------------------


def test_structured_output_fallback_and_arbiter_quorum(tmp_path: Path) -> None:
    tree_sha = "a" * 40

    stream_lines = "\n".join(
        [
            json.dumps(
                {
                    "event": "init",
                    "conversation_id": "conv-1",
                    "init": {"cwd": str(tmp_path.resolve()), "permission_mode": "request-review"},
                }
            ),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conv-1",
                        "status": "SUCCESS",
                        "response": (
                            "Completed independent review.\n```json\n"
                            + json.dumps(
                                {
                                    "verdict": "PASS",
                                    "tree": tree_sha,
                                    "evidence": "Verified unit tests and diff boundaries.",
                                    "findings": [],
                                }
                            )
                            + "\n```"
                        ),
                    },
                }
            ),
        ]
    )
    raw_resp = extract_terminal_response_text(stream_lines)
    assert raw_resp is not None

    decoded = decode_result(stream_lines, project_dir=tmp_path)
    assert decoded.result is None
    assert decoded.raw_text == raw_resp

    recovered = execute_reviewer_with_fallback(
        "carbon-high",
        lambda _attempt: RawReviewerInvocation(
            structured_output=decoded.result,
            raw_text=decoded.raw_text,
            error=decoded.error,
            exit_code=0,
            thread_id=decoded.thread_id,
        ),
        artifacts_dir=tmp_path / "runs-a",
        expected_tree=tree_sha,
    )
    assert recovered.outcome == "valid_verdict"
    assert recovered.recovered_via_raw_json is True
    assert recovered.attempts_used == 1
    assert recovered.verdict is not None and recovered.verdict.verdict == "PASS"

    p1_reviewer = execute_reviewer_with_fallback(
        "codex-reviewer",
        lambda _attempt: RawReviewerInvocation(
            structured_output={
                "verdict": "BLOCK",
                "tree": tree_sha,
                "evidence": "Found TDZ regression in CartView.",
                "findings": [
                    {
                        "severity": "P1",
                        "file": "src/CartView.tsx",
                        "line": 84,
                        "title": "Temporal Dead Zone access before initialization",
                    }
                ],
            }
        ),
        artifacts_dir=tmp_path / "runs-b",
        expected_tree=tree_sha,
    )
    clean_reviewer = execute_reviewer_with_fallback(
        "claude-reviewer",
        lambda _attempt: RawReviewerInvocation(
            structured_output={
                "verdict": "PASS",
                "tree": tree_sha,
                "evidence": "Looks clean.",
                "findings": [],
            }
        ),
        artifacts_dir=tmp_path / "runs-b",
        expected_tree=tree_sha,
    )
    blocked_decision = arbitrate_reviews(
        [recovered, p1_reviewer, clean_reviewer],
        mode="triad",
        deterministic_gate_green=True,
        fix_iteration=0,
        max_fix_iterations=2,
    )
    assert blocked_decision.decision == "BLOCK"
    assert blocked_decision.next_action == "builder_fix_loop"
    assert len(blocked_decision.blocking_findings) == 1
    assert blocked_decision.blocking_findings[0].severity == "P1"

    escalated_decision = arbitrate_reviews(
        [recovered, p1_reviewer, clean_reviewer],
        mode="triad",
        deterministic_gate_green=True,
        fix_iteration=2,
        max_fix_iterations=2,
    )
    assert escalated_decision.decision == "BLOCK"
    assert escalated_decision.next_action == "needs_owner"

    flaky_calls = 0

    def _flaky_reviewer(_attempt: int) -> RawReviewerInvocation:
        nonlocal flaky_calls
        flaky_calls += 1
        return RawReviewerInvocation(
            structured_output=None,
            raw_text="Truncated non-JSON output...",
            error="Invalid Antigravity result: missing native structured_output.",
            exit_code=0,
        )

    flaked = execute_reviewer_with_fallback(
        "carbon-high",
        _flaky_reviewer,
        artifacts_dir=tmp_path / "runs-c",
        expected_tree=tree_sha,
        max_retries=1,
    )
    assert flaky_calls == 2
    assert flaked.outcome == "transport_or_schema_error"
    assert len(flaked.raw_artifact_paths) == 2

    triad_quorum = arbitrate_reviews(
        [clean_reviewer, recovered, flaked],
        mode="triad",
        deterministic_gate_green=True,
    )
    assert triad_quorum.decision == "PASS"
    assert triad_quorum.degraded_quorum is True
    assert triad_quorum.degraded_quorum_receipt is not None
    assert triad_quorum.degraded_quorum_receipt["failed_reviewer"] == "carbon-high"
    assert triad_quorum.degraded_quorum_receipt["quorum"] == "2-of-3"

    single_parked = arbitrate_reviews(
        [flaked],
        mode="single",
        deterministic_gate_green=True,
    )
    assert single_parked.decision == "PARKED"
    assert single_parked.park_status == "review_transport_blocked"
    assert single_parked.burn_builder_retry is False
    assert len(single_parked.raw_artifact_paths) == 2


# ---------------------------------------------------------------------------
# 4. Write-Scope Jail Test (Allowed Globs & `.codex/agents/*` Protection)
# ---------------------------------------------------------------------------


def test_write_scope_jail_blocks_unauthorized_and_codex_agents_edits(tmp_path: Path) -> None:
    repo = _init_repo_with_origin(
        tmp_path,
        "jail-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    base_sha = _git(repo, "rev-parse", "HEAD")
    wt = repo / ".worktrees" / "MYB-400"
    _git(repo, "worktree", "add", "-b", "stackos/MYB-400", str(wt), base_sha)

    (wt / "README.md").write_text("unauthorized doc edit\n", encoding="utf-8")
    out_of_glob = run_deterministic_gate(
        wt,
        repo / ".stackos" / "runs" / "MYB-400",
        [sys.executable, "-c", "print('ok')"],
        base_sha=base_sha,
        allowed_write_globs=("src/**",),
    )
    assert out_of_glob.ok is False
    assert "README.md" in out_of_glob.write_scope.unauthorized_files
    (wt / "README.md").unlink()

    agent_file = wt / ".codex" / "agents" / "delivery.toml"
    original_agent = agent_file.read_text(encoding="utf-8")
    agent_file.write_text(original_agent + "\n# tampered\n", encoding="utf-8")
    codex_violation = check_write_scope(
        wt,
        base_sha,
        allowed_write_globs=("**",),
    )
    assert codex_violation.ok is False
    assert ".codex/agents/delivery.toml" in codex_violation.protected_violations
    agent_file.write_text(original_agent, encoding="utf-8")

    (wt / "src" / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
    passed = run_deterministic_gate(
        wt,
        repo / ".stackos" / "runs" / "MYB-400",
        [
            sys.executable,
            "-c",
            (
                "import os; assert os.environ['CI'] == 'true'; "
                "assert 'LINEAR_API_KEY' not in os.environ"
            ),
        ],
        base_sha=base_sha,
        allowed_write_globs=("src/**",),
    )
    assert passed.ok is True
    assert passed.tree_sha is not None
    assert passed.write_scope.touched_files == ("src/app.py",)


# ---------------------------------------------------------------------------
# 5. Repo-Pinned Preset Version Tolerance Test (Phase 4)
# ---------------------------------------------------------------------------


def test_repo_pinned_preset_version_tolerance(tmp_path: Path) -> None:
    store_dir = tmp_path / "preset-store"
    (store_dir / "stackos.sdlc.delivery").mkdir(parents=True)
    (store_dir / "stackos.sdlc.delivery" / "0.7.34.yaml").write_text(
        "key: stackos.sdlc.delivery\nversion: 0.7.34\nname: Delivery v0.7.34\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "stackos.db"
    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            ProjectSetupReceipt(
                project_id=18,
                workflow_key="engineering.tracked-delivery",
                revision=1,
                successful_json={
                    "verification": {
                        "sources": [
                            {
                                "kind": "specialist",
                                "key": "stackos.sdlc.delivery",
                                "version": "0.7.33",
                                "content": {"key": "stackos.sdlc.delivery", "version": "0.7.33"},
                            }
                        ]
                    }
                },
                latest_result_json={},
            )
        )
        session.commit()

    settings = Settings(data_dir=tmp_path, state_dir=tmp_path)
    resolver = VersionedPresetResolver(
        settings=settings,
        preset_store_dir=store_dir,
        min_floors={"stackos.sdlc.delivery": "0.3.0"},
        revoked_versions={"stackos.sdlc.delivery": {"0.3.0"}},
        stackos_repo_root=tmp_path,
    )

    r_34 = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.7.34", ".codex/agents/formabrick-delivery.toml")
    )
    assert r_34.hard_stop is False
    assert r_34.code == "REPO_PIN_BEHIND_LATEST"
    assert r_34.resolved_version == "0.7.34"

    r_33 = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.7.33", ".codex/agents/formabrick-delivery.toml"),
        project_id=18,
    )
    assert r_33.hard_stop is False
    assert r_33.resolved_from == "project_setup_receipt"

    r_33_other_proj = resolver.resolve_pin(
        RepoPresetPin(
            "stackos.sdlc.delivery", "0.7.33", ".codex/agents/mybrickstack-delivery.toml"
        ),
        project_id=17,
    )
    assert r_33_other_proj.hard_stop is True
    assert r_33_other_proj.code == "PRESET_VERSION_MISSING"

    r_deprecated = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.2.9", ".codex/agents/old.toml")
    )
    assert r_deprecated.hard_stop is True
    assert r_deprecated.code == "PRESET_VERSION_DEPRECATED"

    r_missing = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.9.99", ".codex/agents/future.toml")
    )
    assert r_missing.hard_stop is True
    assert r_missing.code == "PRESET_VERSION_MISSING"
    engine.dispose()


# ---------------------------------------------------------------------------
# 6. Headless CLI & Zero-Popup Linear Bus Loop (`preflight`, `deliver`, `watch`)
# ---------------------------------------------------------------------------


def test_headless_deliver_watch_and_cli_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample_pr_url = f"https://{_GH_HOST}/example/project/pull/42"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_test_token")
    monkeypatch.delenv("STACKOS_REPOS_FILE", raising=False)

    repo = _init_repo_with_origin(
        tmp_path,
        "myBrickStack",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        "repos:\n"
        "  myBrickStack:\n"
        f'    path: "{repo}"\n'
        f'    gateCommand: ["{sys.executable}", "-c", "print(\'gate-green\')"]\n',
        encoding="utf-8",
    )
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()

    cli_runner = CliRunner()
    monkeypatch.setenv("STACKOS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(settings.state_dir))
    res = cli_runner.invoke(app, ["headless", "preflight", "--offline", "--json"])
    assert res.exit_code == 0, res.output
    preflight_json = json.loads(res.stdout)
    assert preflight_json["ok"] is True
    assert preflight_json["repositories"][0]["name"] == "myBrickStack"

    issue_state: dict[str, Any] = {
        "id": "iss-325",
        "identifier": "MYB-325",
        "number": 325,
        "title": "Fix structured review stall",
        "description": "Harden structured review fallback.",
        "url": "",
        "updatedAt": "2026-12-30T10:00:00Z",
        "creator": {"id": "u-adi", "name": "Adi", "email": "adi@example.org"},
        "state": {"id": "st-todo", "name": "Todo", "type": "unstarted"},
        "team": {"id": "team-myb", "key": "MYB", "name": "MYB"},
        "project": {"id": "proj-17", "name": "myBrickStack"},
        "labels": {"nodes": [{"id": "lbl-q", "name": "stackos"}]},
        "comments": {"nodes": []},
    }
    label_catalog = [
        {"id": "lbl-q", "name": "stackos"},
        {"id": "lbl-owner", "name": "needs-owner"},
        {"id": "lbl-urgent", "name": "urgent"},
    ]
    state_catalog = [
        {"id": "st-todo", "name": "Todo", "type": "unstarted"},
        {"id": "st-prog", "name": "In Progress", "type": "started"},
        {"id": "st-rev", "name": "In Review", "type": "started"},
    ]
    seen_queue_filters: list[dict[str, Any]] = []

    def _linear_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        q = body["query"]
        v = body.get("variables") or {}
        if "query StackOSHeadlessIssue(" in q:
            return httpx.Response(200, json={"data": {"issues": {"nodes": [issue_state]}}})
        if "StackOSHeadlessIssueLabels" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "issue": {
                            "id": issue_state["id"],
                            "labels": {
                                "nodes": issue_state["labels"]["nodes"],
                                "pageInfo": {"hasNextPage": False},
                            },
                        }
                    }
                },
            )
        if "StackOSHeadlessTeamMeta" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "team": {
                            "id": "team-myb",
                            "key": "MYB",
                            "name": "MYB",
                            "states": {"nodes": state_catalog},
                            "labels": {"nodes": label_catalog},
                        },
                        "issueLabels": {"nodes": label_catalog},
                    }
                },
            )
        if "StackOSHeadlessIssueUpdate" in q:
            inp = v["input"]
            if "stateId" in inp:
                issue_state["state"] = next(s for s in state_catalog if s["id"] == inp["stateId"])
            if "labelIds" in inp:
                issue_state["labels"] = {
                    "nodes": [lbl for lbl in label_catalog if lbl["id"] in inp["labelIds"]]
                }
            return httpx.Response(
                200, json={"data": {"issueUpdate": {"success": True, "issue": issue_state}}}
            )
        if "StackOSHeadlessCommentCreate" in q:
            cid = f"cmt-{len(issue_state['comments']['nodes']) + 1}"
            now_str = datetime.now(tz=UTC).isoformat()
            issue_state["comments"]["nodes"].append(
                {
                    "id": cid,
                    "body": v["body"],
                    "createdAt": now_str,
                    "user": {"id": "u-bot", "name": "StackOS"},
                }
            )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "commentCreate": {
                            "success": True,
                            "comment": {"id": cid, "createdAt": now_str},
                        }
                    }
                },
            )
        if "StackOSHeadlessQueue" in q:
            flt = v.get("filter") or {}
            # Linear's GraphQL IssueFilter input type rejects top-level/nested `not` fields.
            if "not" in flt or any(
                isinstance(clause, dict) and "not" in clause for clause in (flt.get("and") or [])
            ):
                return httpx.Response(
                    400,
                    json={
                        "errors": [
                            {
                                "message": (
                                    'Field "not" is not defined by type "IssueFilter". '
                                    'Did you mean "or"?'
                                ),
                                "extensions": {"code": "BAD_USER_INPUT"},
                            }
                        ]
                    },
                )
            seen_queue_filters.append(flt)
            has_owner = any(lbl["name"] == "needs-owner" for lbl in issue_state["labels"]["nodes"])
            nodes = [] if has_owner or issue_state["state"]["name"] != "Todo" else [issue_state]
            return httpx.Response(200, json={"data": {"issues": {"nodes": nodes}}})
        raise AssertionError(f"Unexpected GraphQL query: {q}")

    linear = LinearHeadlessClient(
        api_key="lin_api_test_token",
        transport=httpx.MockTransport(_linear_handler),
    )

    def _concurrent_label_builder(_c: Any, _wt: Path, _p: dict[str, Any]) -> dict[str, Any]:
        # Simulate another user adding `urgent` in Linear while builder runs (F-09).
        issue_state["labels"]["nodes"].append({"id": "lbl-urgent", "name": "urgent"})
        return {
            "status": "blocked",
            "summary": "Clarify fallback retry cap",
            "blocker_question": "Should Carbon High retry once or twice?",
            "recommendation": "Use 1 automatic retry per Phase 3.",
        }

    first_outcome = deliver_issue(
        "MYB-325",
        settings=settings,
        linear_client=linear,
        home=tmp_path,
        fetch_remote=False,
        builder_fn=_concurrent_label_builder,
    )
    assert first_outcome.status == "escalated_needs_owner"
    applied_label_names = {n["name"] for n in issue_state["labels"]["nodes"]}
    assert {"stackos", "urgent", "needs-owner"} <= applied_label_names
    assert "### StackOS Decision Card" in issue_state["comments"]["nodes"][-1]["body"]

    idle_tick = watch_once(settings=settings, linear_client=linear, home=tmp_path)
    assert idle_tick["action"] == "idle"
    assert seen_queue_filters and seen_queue_filters[0]["and"] == [
        {"labels": {"some": {"name": {"eqIgnoreCase": "stackos"}}}},
        {"labels": {"every": {"name": {"neqIgnoreCase": "needs-owner"}}}},
    ]

    issue_state["labels"] = {"nodes": [{"id": "lbl-q", "name": "stackos"}]}
    issue_state["comments"]["nodes"].append(
        {
            "id": "cmt-owner-reply",
            "body": "Approved: use 1 automatic retry.",
            "createdAt": (datetime.now(tz=UTC) + timedelta(seconds=5)).isoformat(),
            "user": {"id": "u-adi", "name": "Adi"},
        }
    )
    captured_replies: list[str | None] = []

    def _resumed_builder(_c: Any, wt: Path, prompt: dict[str, Any]) -> dict[str, Any]:
        captured_replies.append(prompt.get("owner_reply"))
        (wt / "src" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
        return {"status": "ready", "summary": "Implemented retry=1"}

    def _resumed_reviewers(
        _c: Any, _wt: Path, _mode: Any, ctx: dict[str, Any]
    ) -> list[tuple[str, Any]]:
        return [
            (
                "carbon-high",
                lambda _a: RawReviewerInvocation(
                    structured_output={
                        "verdict": "PASS",
                        "tree": ctx["candidate_tree_sha"],
                        "evidence": "All checks green.",
                        "findings": [],
                    }
                ),
            )
        ]

    resumed_tick = watch_once(
        settings=settings,
        linear_client=linear,
        home=tmp_path,
        deliver_fn=lambda issue_id, **kw: deliver_issue(
            issue_id,
            **kw,
            fetch_remote=False,
            builder_fn=_resumed_builder,
            reviewer_factory=_resumed_reviewers,
            publish_fn=lambda *_a, **_k: sample_pr_url,
        ),
    )
    assert resumed_tick["action"] == "resumed_parked"
    assert resumed_tick["outcome"]["status"] == "published_draft_pr"
    assert resumed_tick["outcome"]["pr_url"] == sample_pr_url
    assert captured_replies == ["Approved: use 1 automatic retry."]
    assert issue_state["state"]["name"] == "In Review"


# ---------------------------------------------------------------------------
# 7. Round 1 Security & Reliability Regression Suite (`F-01`..`F-15`)
# ---------------------------------------------------------------------------


def test_round1_regressions_jail_symlinks_and_gemini_gh_publisher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # F-01: single-segment `*` must never cross `/` directory boundaries.
    assert path_matches_any_glob("README.md", ("*.md",)) is True
    assert path_matches_any_glob("src/secret.md", ("*.md",)) is False
    assert path_matches_any_glob("src/nested/app.py", ("src/**",)) is True
    assert path_matches_any_glob("src/app.py", ("src/*.py",)) is True
    assert path_matches_any_glob("src/nested/app.py", ("src/*.py",)) is False

    # Backward compatibility: symlinked repository paths in repos.yaml remain supported
    # and canonicalize cleanly to the real checkout root.
    real_repo = _init_repo_with_origin(
        tmp_path,
        "real-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    symlink_repo = tmp_path / "symlink-repo"
    symlink_repo.symlink_to(real_repo)
    sym_cfg = tmp_path / "symlink-repos.yaml"
    sym_cfg.write_text(f'repos:\n  symRepo: "{symlink_repo}"\n', encoding="utf-8")
    monkeypatch.setenv("STACKOS_REPOS_FILE", str(sym_cfg))
    loaded_sym = load_repos()
    assert loaded_sym["symRepo"].resolve(strict=True) == real_repo.resolve(strict=True)
    monkeypatch.delenv("STACKOS_REPOS_FILE", raising=False)

    # F-11: protected control-plane paths & intermediate directory symlink escape.
    base_sha = _git(real_repo, "rev-parse", "HEAD")
    wt = real_repo / ".worktrees" / "MYB-501"
    _git(real_repo, "worktree", "add", "-b", "stackos/MYB-501", str(wt), base_sha)

    (wt / "AGENTS.md").write_text("tampered governance\n", encoding="utf-8")
    gov_scope = check_write_scope(wt, base_sha, allowed_write_globs=("**",))
    assert gov_scope.ok is False
    assert "AGENTS.md" in gov_scope.protected_violations
    (wt / "AGENTS.md").unlink()

    outside_dir = tmp_path / "outside-secret"
    outside_dir.mkdir()
    (outside_dir / "payload.py").write_text("X = 1\n", encoding="utf-8")
    (wt / "src" / "escape").symlink_to(outside_dir)
    sym_scope = check_write_scope(wt, base_sha, allowed_write_globs=("src/**",))
    assert sym_scope.ok is False
    assert "src/escape" in sym_scope.unauthorized_files
    (wt / "src" / "escape").unlink()

    # F-03: `_publish_draft_pr` with `gemini-gh` uses `push-and-pr --body-file --draft`.
    expected_pr_url = f"https://{_GH_HOST}/example/real-repo/pull/99"
    fake_gemini_gh = tmp_path / ".local" / "bin" / "gemini-gh"
    fake_gemini_gh.parent.mkdir(parents=True)
    cmd_log = tmp_path / "gemini-gh-args.json"
    fake_gemini_gh.write_text(
        "import json, sys\n"
        f"open({str(cmd_log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print(json.dumps({{'url': {expected_pr_url!r}}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "stackos.headless.runner._resolve_pr_publisher",
        lambda: ("gemini-gh", str(fake_gemini_gh)),
    )
    (wt / "src" / "app.py").write_text("VALUE = 501\n", encoding="utf-8")
    logs_dir = real_repo / ".stackos" / "runs" / "MYB-501"
    logs_dir.mkdir(parents=True, exist_ok=True)
    good_cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    good_cfg.parent.mkdir(parents=True, exist_ok=True)
    good_cfg.write_text(f'repos:\n  realRepo: "{real_repo}"\n', encoding="utf-8")
    _, contracts = load_repo_contracts(
        home=tmp_path,
        settings=Settings(data_dir=tmp_path / "d", state_dir=tmp_path / "s"),
    )
    from stackos.headless.jail import compute_worktree_tree_sha

    pr_url = _publish_draft_pr(
        wt,
        logs_dir,
        contracts["realRepo"],
        {"identifier": "MYB-501", "title": "Verify gemini-gh publisher"},
        tree_sha=compute_worktree_tree_sha(wt),
        base_sha=base_sha,
    )
    assert pr_url == expected_pr_url
    recorded_args = json.loads(cmd_log.read_text(encoding="utf-8"))
    assert recorded_args[0] == "push-and-pr"
    assert "--draft" in recorded_args
    assert "--body-file" in recorded_args


def test_round1_regressions_lease_toctou_and_bidirectional_daemon_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [datetime(2026, 12, 30, 8, 0, 0, tzinfo=UTC)]
    live_pids: set[int] = set()
    state_dir = tmp_path / "state"
    wt = tmp_path / "wt"
    wt.mkdir()

    def _on_grace_sleep(_sec: float) -> None:
        # Simulate another worker reaping/releasing the dead lease and acquiring a fresh lease
        # during the unlocked wake-grace sleep window (F-04).
        inner = SliceLeaseManager(
            state_dir,
            wake_grace_seconds=0.0,
            hostname="mac.local",
            now_fn=lambda: clock[0],
            pid_alive_fn=lambda pid, _s: pid in live_pids,
        )
        inner.reap_if_stale()
        live_pids.add(777_777)
        inner.acquire(issue_id="MYB-NEW", worktree_path=wt, pid=777_777)

    mgr = SliceLeaseManager(
        state_dir,
        wake_grace_seconds=0.01,
        max_history_entries=3,
        hostname="mac.local",
        now_fn=lambda: clock[0],
        pid_alive_fn=lambda pid, _s: pid in live_pids,
        sleep_fn=_on_grace_sleep,
    )

    live_pids.add(111_111)
    mgr.acquire(issue_id="MYB-OLD", worktree_path=wt, pid=111_111)
    live_pids.remove(111_111)
    clock[0] = clock[0] + timedelta(minutes=5)

    outcome = mgr.reap_if_stale()
    assert outcome.reaped is False
    assert outcome.reason == "lease_replaced"
    assert mgr.inspect()["active_lease"]["issueId"] == "MYB-NEW"

    # F-12: history bounded at max_history_entries=3.
    simple_mgr = SliceLeaseManager(
        tmp_path / "bounded-state",
        wake_grace_seconds=0.0,
        max_history_entries=3,
        hostname="mac.local",
        now_fn=lambda: clock[0],
        pid_alive_fn=lambda _p, _s: True,
    )
    for idx in range(5):
        ls = simple_mgr.acquire(issue_id=f"MYB-{idx}", worktree_path=wt, pid=100 + idx)
        simple_mgr.release(ls.leaseId, final_status="completed")
    hist = simple_mgr.inspect()["history"]
    assert len(hist) == 3
    assert [h["issueId"] for h in hist] == ["MYB-2", "MYB-3", "MYB-4"]

    # F-05: Bidirectional exclusion between daemon task_delivery and CLI headless runner.
    repo = _init_repo_with_origin(
        tmp_path,
        "myBrickStack",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        "repos:\n"
        "  myBrickStack:\n"
        f'    path: "{repo}"\n'
        f'    gateCommand: ["{sys.executable}", "-c", "print(\'ok\')"]\n',
        encoding="utf-8",
    )
    settings = Settings(data_dir=tmp_path / "daemon-data", state_dir=tmp_path / "daemon-state")
    settings.ensure_dirs()
    monkeypatch.setenv("STACKOS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(settings.state_dir))

    engine = create_engine(f"sqlite:///{settings.db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        p17 = Project(
            id=17,
            slug="mybrickstack",
            name="myBrickStack",
            domain="mybrickstack.local",
            locale="en-US",
            is_active=True,
            primary_workspace_binding_id=17,
        )
        wb17 = WorkspaceBinding(
            id=17,
            project_id=17,
            repo_fingerprint="path:17",
            git_remote_url=f"git@{_GH_HOST}:justguy/myBrickStack.git",
            normalized_repo_name="myBrickStack",
            last_known_root=str(repo),
        )
        tracker = TaskTracker(project_id=17, key="default", name="Tracker", config_json={})
        session.add_all([p17, wb17, tracker])
        session.flush()
        active_task = TrackerTask(
            project_id=17,
            tracker_id=tracker.id or 1,
            key="T-1",
            title="Active daemon delivery",
            status=TrackerItemStatus.IN_PROGRESS,
            source_kind=TrackerSourceKind.MANUAL,
            metadata_json={"delivery": {"status": "running", "project_dir": str(repo)}},
        )
        other_task = TrackerTask(
            project_id=17,
            tracker_id=tracker.id or 1,
            key="T-2",
            title="Second daemon delivery",
            status=TrackerItemStatus.NOT_STARTED,
            source_kind=TrackerSourceKind.MANUAL,
            metadata_json={},
        )
        session.add_all([active_task, other_task])
        session.commit()

    linear = LinearHeadlessClient(
        api_key="lin_test",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "id": "iss-900",
                                    "identifier": "MYB-900",
                                    "title": "Blocked by daemon",
                                    "description": "",
                                    "project": {"name": "myBrickStack"},
                                    "team": {"key": "MYB", "name": "MYB"},
                                    "labels": {"nodes": []},
                                    "comments": {"nodes": []},
                                }
                            ]
                        }
                    }
                },
            )
        ),
    )
    with pytest.raises(SliceLeaseConflictError, match="Daemon task_delivery"):
        deliver_issue(
            "MYB-900",
            settings=settings,
            linear_client=linear,
            home=tmp_path,
            fetch_remote=False,
        )

    with Session(engine) as session:
        task1 = session.get(TrackerTask, 1)
        task2 = session.get(TrackerTask, 2)
        assert task1 is not None and task2 is not None
        task1.status = TrackerItemStatus.COMPLETE
        task1.metadata_json = {"delivery": {"status": "completed"}}
        session.add(task1)
        session.commit()

        daemon_lease_mgr = SliceLeaseManager(settings.state_dir)
        hl = daemon_lease_mgr.acquire(
            issue_id="MYB-901",
            worktree_path=repo / ".worktrees" / "MYB-901",
            project_id=17,
            repo_path=repo,
            pid=os.getpid(),
        )
        assert _headless_lease_conflicts(hl.to_dict(), project_id=17, directory=repo) is True
        with pytest.raises(ValidationError, match="already owned by an active task") as exc_info:
            _require_delivery_directory(session, task2, repo.resolve())
        assert (exc_info.value.data or {}).get("headless_issue_id") == "MYB-901"
        daemon_lease_mgr.release(hl.leaseId)
    engine.dispose()


def test_round1_regressions_verdict_validation_base_pins_and_transport_parked_watch(
    tmp_path: Path,
) -> None:
    tree_sha = "c" * 40

    # F-06: Example fenced JSON block must not shadow a subsequent unfenced JSON verdict.
    mixed_text = (
        'Example schema:\n```json\n{"verdict": "EXAMPLE", "note": "not a verdict"}\n```\n'
        "Final verdict:\n"
        + json.dumps(
            {
                "verdict": "PASS",
                "tree": tree_sha,
                "evidence": "Verified diff against candidate tree.",
                "findings": [],
            }
        )
    )
    recovered = extract_strict_review_verdict(mixed_text, expected_tree=tree_sha)
    assert recovered is not None
    assert recovered.verdict == "PASS"
    assert recovered.tree == tree_sha

    # F-07: Missing `tree` on PASS must be rejected when expected_tree is provided;
    # mismatched `tree` on BLOCK must also be rejected; PASS with P1 must be rejected.
    with pytest.raises(ValueError, match="missing explicit candidate tree SHA"):
        validate_review_verdict_dict(
            {"verdict": "PASS", "evidence": "no tree", "findings": []},
            expected_tree=tree_sha,
        )
    with pytest.raises(ValueError, match="!= candidate tree"):
        validate_review_verdict_dict(
            {
                "verdict": "BLOCK",
                "tree": "d" * 40,
                "evidence": "stale tree block",
                "findings": [{"severity": "P1", "file": "src/app.py", "line": 1, "title": "Bug"}],
            },
            expected_tree=tree_sha,
        )
    from jsonschema import ValidationError as JsonSchemaValidationError

    with pytest.raises((ValueError, JsonSchemaValidationError)):
        validate_review_verdict_dict(
            {
                "verdict": "BLOCK",
                "tree": tree_sha,
                "evidence": "blank file",
                "findings": [{"severity": "P1", "file": "   ", "line": 1, "title": "Bug"}],
            },
            expected_tree=tree_sha,
        )
    with pytest.raises(ValueError, match="cannot contain P0/P1"):
        validate_review_verdict_dict(
            {
                "verdict": "PASS",
                "tree": tree_sha,
                "evidence": "contradictory pass",
                "findings": [
                    {"severity": "P1", "file": "src/app.py", "line": 2, "title": "Real P1"}
                ],
            },
            expected_tree=tree_sha,
        )

    # F-10: `origin/<base_branch>` preset pins are authoritative over tampered working-tree pins.
    repo = _init_repo_with_origin(
        tmp_path,
        "pin-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.34 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    (repo / ".codex" / "agents" / "delivery.toml").write_text(
        'name = "delivery"\ndeveloper_instructions = """\n'
        "Preset: stackos.sdlc.delivery v0.9.99 (required)\n"
        '"""\n',
        encoding="utf-8",
    )
    cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(f'repos:\n  pinRepo: "{repo}"\n', encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "d", state_dir=tmp_path / "s")
    settings.ensure_dirs()
    _, contracts = load_repo_contracts(home=tmp_path, settings=settings)
    contract = contracts["pinRepo"]
    assert contract.base_ref_preset_pins["stackos.sdlc.delivery"].version == "0.7.34"
    assert contract.preset_pins["stackos.sdlc.delivery"].version == "0.9.99"

    store_dir = tmp_path / "store"
    (store_dir / "stackos.sdlc.delivery").mkdir(parents=True)
    (store_dir / "stackos.sdlc.delivery" / "0.7.34.yaml").write_text(
        "key: stackos.sdlc.delivery\nversion: 0.7.34\n", encoding="utf-8"
    )
    (store_dir / "stackos.sdlc.delivery-reviewer").mkdir(parents=True)
    (store_dir / "stackos.sdlc.delivery-reviewer" / "0.6.36.yaml").write_text(
        "key: stackos.sdlc.delivery-reviewer\nversion: 0.6.36\n", encoding="utf-8"
    )
    resolver = VersionedPresetResolver(
        settings=settings,
        preset_store_dir=store_dir,
        stackos_repo_root=tmp_path,
    )
    resolved_pins = {r.preset_id: r for r in resolver.resolve_contract_presets(contract)}
    assert resolved_pins["stackos.sdlc.delivery"].pinned_version == "0.7.34"
    assert resolved_pins["stackos.sdlc.delivery"].hard_stop is False

    # F-14: `watch_once` surfaces `parked_transport_blocked` for `review_transport_blocked` runs.
    runs_dir = repo / ".stackos" / "runs" / "PIN-10"
    runs_dir.mkdir(parents=True)
    (runs_dir / "parked.json").write_text(
        json.dumps(
            {
                "issue_id": "PIN-10",
                "status": "review_transport_blocked",
                "parked_at": "2026-12-30T10:00:00+00:00",
                "bot_comment_id": None,
                "reason": "Carbon High missing structured_output after retry",
                "raw_artifacts": [],
            }
        ),
        encoding="utf-8",
    )
    linear = LinearHeadlessClient(
        api_key="lin_test",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": (
                                []
                                if "StackOSHeadlessQueue"
                                in json.loads(req.content.decode("utf-8"))["query"]
                                else [
                                    {
                                        "id": "iss-pin-10",
                                        "identifier": "PIN-10",
                                        "title": "Transport parked",
                                        "labels": {"nodes": []},
                                        "comments": {"nodes": []},
                                    }
                                ]
                            )
                        }
                    }
                },
            )
        ),
    )
    tick = watch_once(settings=settings, linear_client=linear, home=tmp_path)
    assert tick["action"] == "idle"
    assert tick["parked_transport_blocked"] == ["PIN-10"]


# ---------------------------------------------------------------------------
# 8. Round 2 Adversarial Review Regression Suite (F01-F09, F11-F15)
# ---------------------------------------------------------------------------


def test_round2_f01_f06_f13_tree_locked_publish_setup_conflict_and_pre_prepare_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.headless.jail import compute_worktree_tree_sha, snapshot_protected_control_state
    from stackos.headless.runner import _assert_no_active_daemon_delivery

    repo = _init_repo_with_origin(
        tmp_path,
        "pub-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        "repos:\n"
        "  pubRepo:\n"
        f'    path: "{repo}"\n'
        '    allowedWriteGlobs: ["src/**"]\n'
        f'    gateCommand: ["{sys.executable}", "-c", "print(\'ok\')"]\n',
        encoding="utf-8",
    )
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()
    _, contracts = load_repo_contracts(home=tmp_path, settings=settings)
    contract = contracts["pubRepo"]

    # F01: Publication refuses post-review tree drift or unauthorized file injection.
    base_sha = _git(repo, "rev-parse", "HEAD")
    wt = repo / ".worktrees" / "MYB-701"
    logs = repo / ".stackos" / "runs" / "MYB-701"
    logs.mkdir(parents=True)
    _git(repo, "worktree", "add", "-b", "stackos/MYB-701", str(wt), base_sha)
    baseline_snap = snapshot_protected_control_state(wt)
    (wt / "src" / "app.py").write_text("VALUE = 701\n", encoding="utf-8")
    approved_tree = compute_worktree_tree_sha(wt)

    # Simulate lingering process modifying file after review approval.
    (wt / "src" / "app.py").write_text("VALUE = 9999\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="drifted from approved tree"):
        _publish_draft_pr(
            wt,
            logs,
            contract,
            {"identifier": "MYB-701", "title": "Tree lock"},
            tree_sha=approved_tree,
            base_sha=base_sha,
            baseline_control_snapshot=baseline_snap,
        )

    # Restore exact approved content and verify explicit verified SHA is pushed.
    (wt / "src" / "app.py").write_text("VALUE = 701\n", encoding="utf-8")
    fake_gh = tmp_path / "fake-gh"
    fake_gh.write_text(
        f'#!/bin/sh\nif [ "$2" = "view" ]; then exit 1; fi\n'
        f'echo "https://{_GH_HOST}/org/pub-repo/pull/701"\n',
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)
    monkeypatch.setattr(
        "stackos.headless.runner._resolve_pr_publisher", lambda: ("gh", str(fake_gh))
    )
    pr_url = _publish_draft_pr(
        wt,
        logs,
        contract,
        {"identifier": "MYB-701", "title": "Tree lock"},
        tree_sha=approved_tree,
        base_sha=base_sha,
        baseline_control_snapshot=baseline_snap,
    )
    assert pr_url.endswith("/pull/701")
    pushed_tree = _git(
        repo.parent / "pub-repo-origin.git", "rev-parse", "refs/heads/stackos/MYB-701^{tree}"
    )
    assert pushed_tree == approved_tree

    # F06: setup_directories conflict and unexpected setup errors must NOT be swallowed.
    engine = create_engine(f"sqlite:///{settings.db_path}")
    SQLModel.metadata.create_all(engine)
    engine.dispose()
    import stackos.project_setup_execution as pse

    monkeypatch.setattr(pse, "setup_directories", lambda _session: [str(repo)])
    with pytest.raises(SliceLeaseConflictError, match="Active StackOS Project Setup"):
        _assert_no_active_daemon_delivery(contract, settings)

    def _boom(_session: Session) -> list[str]:
        raise RuntimeError("setup registry read failed")

    monkeypatch.setattr(pse, "setup_directories", _boom)
    with pytest.raises(RuntimeError, match="setup registry read failed"):
        _assert_no_active_daemon_delivery(contract, settings)
    monkeypatch.setattr(pse, "setup_directories", lambda _session: [])

    # F13: deliver_issue (both dry_run and full) acquires lease BEFORE creating worktree/logs.
    lease_mgr = SliceLeaseManager(Path(settings.state_dir), pid_alive_fn=lambda _p, _s: True)
    held = lease_mgr.acquire(issue_id="MYB-HELD", worktree_path=wt, pid=os.getpid())
    linear = LinearHeadlessClient(
        api_key="lin_test",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "id": "u-702",
                                    "identifier": "MYB-702",
                                    "title": "Blocked before worktree",
                                    "description": "Repo: pubRepo",
                                    "labels": {"nodes": []},
                                    "comments": {"nodes": []},
                                }
                            ]
                        }
                    }
                },
            )
        ),
    )
    for is_dry in (True, False):
        with pytest.raises(SliceLeaseConflictError):
            deliver_issue(
                "MYB-702",
                dry_run=is_dry,
                settings=settings,
                linear_client=linear,
                fetch_remote=False,
                home=tmp_path,
            )
        assert not (repo / ".worktrees" / "MYB-702").exists()
        assert not (repo / ".stackos" / "runs" / "MYB-702").exists()
    lease_mgr.release(held.leaseId)


def test_round2_f02_f03_f11_f15_production_raw_text_p1_preservation_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from plugins.engineering.scripts.bounded_slice import command_env
    from stackos.headless.review import REVIEW_VERDICT_JSON_SCHEMA
    from stackos.host_mcp.agent_execution import execute_json_agent
    from stackos.host_mcp.discovery import scrubbed_controller_secrets_scope, subprocess_env_for_cli

    tree_sha = "e" * 40

    # F02: Test through real execute_json_agent() + antigravity decode_result() boundary.
    fake_antigravity = tmp_path / "fake_ag.py"
    fake_antigravity.write_text(
        "import json, sys\n"
        "_ = sys.stdin.read()\n"
        "cwd = sys.argv[1]\n"
        "code = int(sys.argv[2])\n"
        "tree = sys.argv[3]\n"
        "print(json.dumps({'event': 'init', 'conversation_id': 'ag-conv-9', "
        "'init': {'cwd': cwd, 'permission_mode': 'request-review'}}))\n"
        "resp = 'Review complete.\\n```json\\n' + json.dumps({"
        "'verdict': 'PASS', 'tree': tree, "
        "'evidence': 'Verified via execute_json_agent.', 'findings': []"
        "}) + '\\n```'\n"
        "print(json.dumps({'event': 'result', 'result': {"
        "'conversation_id': 'ag-conv-9', 'status': 'SUCCESS', 'response': resp}}))\n"
        "sys.exit(code)\n",
        encoding="utf-8",
    )
    prod_res = execute_json_agent(
        [sys.executable, str(fake_antigravity), str(tmp_path.resolve()), "0", tree_sha],
        tmp_path,
        "review prompt",
        REVIEW_VERDICT_JSON_SCHEMA,
        "Antigravity",
        lambda stdout: decode_result(stdout, project_dir=tmp_path),
    )
    assert prod_res.result is None
    assert prod_res.raw_text is not None
    recovered = execute_reviewer_with_fallback(
        "carbon-high",
        lambda _a: RawReviewerInvocation(
            structured_output=prod_res.result,
            raw_text=prod_res.raw_text,
            error=prod_res.error,
            exit_code=prod_res.exit_code or 0,
            thread_id=prod_res.thread_id,
        ),
        artifacts_dir=tmp_path / "f02-artifacts",
        expected_tree=tree_sha,
    )
    assert recovered.outcome == "valid_verdict"
    assert recovered.recovered_via_raw_json is True
    assert recovered.verdict is not None and recovered.verdict.verdict == "PASS"

    failed_proc_res = execute_json_agent(
        [sys.executable, str(fake_antigravity), str(tmp_path.resolve()), "2", tree_sha],
        tmp_path,
        "review prompt",
        REVIEW_VERDICT_JSON_SCHEMA,
        "Antigravity",
        lambda stdout: decode_result(stdout, project_dir=tmp_path),
    )
    assert failed_proc_res.raw_text is None

    # Exercise the FULL production _default_host_reviewer_factory -> host_mcp.run_agent ->
    # antigravity_execution.run_agent -> execute_json_agent boundary!
    import stackos.host_mcp.adapters.antigravity as ag_adapter
    import stackos.host_mcp.adapters.antigravity_execution as ag_exec
    import stackos.host_mcp.service as hmcp_service
    from stackos.headless.config import RepoContract
    from stackos.headless.lease import HeadlessExecutionFence
    from stackos.headless.runner import _default_host_reviewer_factory

    ag_home = tmp_path / "ag-home"
    ag_settings = ag_home / ".gemini" / "antigravity-cli" / "settings.json"
    ag_settings.parent.mkdir(parents=True)
    ag_settings.write_text('{"permissions": {"allow": []}}', encoding="utf-8")
    fake_agy_bin = tmp_path / "fake-agy"
    fake_agy_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('1.5.14')\n"
        "    sys.exit(0)\n"
        "if 'models' in sys.argv:\n"
        "    print('gemini-4-carbon-high\\tGemini 4 Carbon High')\n"
        "    sys.exit(0)\n"
        "cwd = os.getcwd()\n"
        f"tree = {tree_sha!r}\n"
        "print(json.dumps({'event': 'init', 'conversation_id': 'ag-full-1', "
        "'init': {'cwd': cwd, 'permission_mode': 'proceed-in-sandbox'}}), flush=True)\n"
        "resp = '```json\\n' + json.dumps({"
        "'verdict': 'PASS', 'tree': tree, "
        "'evidence': 'Full run_agent boundary verified.', 'findings': []"
        "}) + '\\n```'\n"
        "print(json.dumps({'event': 'result', 'result': {"
        "'conversation_id': 'ag-full-1', 'status': 'SUCCESS', 'response': resp}}), flush=True)\n",
        encoding="utf-8",
    )
    fake_agy_bin.chmod(0o755)
    monkeypatch.setattr(ag_exec, "default_home", lambda: ag_home)
    monkeypatch.setattr(hmcp_service, "default_home", lambda: ag_home)
    monkeypatch.setattr(ag_exec, "resolve_antigravity_bin", lambda: str(fake_agy_bin))
    monkeypatch.setattr(ag_adapter, "resolve_antigravity_bin", lambda: str(fake_agy_bin))

    dummy_contract = RepoContract(
        name="agRepo",
        repo_path=tmp_path.resolve(),
        config_path=tmp_path / "repos.yaml",
        base_branch="main",
        project_id=18,
        project_slug="formabrick",
        project_name="FormABrick",
        workspace_binding_id=18,
        git_remote_url=None,
        gate_command=(sys.executable, "-c", "pass"),
        allowed_write_globs=("**",),
        max_files=5,
        preset_pins=(),
        delivery_config={
            "agents": {
                "review_agent": {
                    "host_key": "antigravity",
                    "model": "gemini-4-carbon-high",
                }
            }
        },
    )
    full_fence_mgr = SliceLeaseManager(tmp_path / "f02-lease-state", wake_grace_seconds=0.0)
    full_lease = full_fence_mgr.acquire(issue_id="MYB-F02", worktree_path=tmp_path, pid=os.getpid())
    full_fence = HeadlessExecutionFence(full_fence_mgr, full_lease.leaseId)
    callers = _default_host_reviewer_factory(
        dummy_contract,
        tmp_path.resolve(),
        "single",
        {"issue_id": "MYB-F02", "candidate_tree_sha": tree_sha},
        execution_fence=full_fence,
    )
    full_recovered = execute_reviewer_with_fallback(
        callers[0][0],
        callers[0][1],
        artifacts_dir=tmp_path / "f02-full-artifacts",
        expected_tree=tree_sha,
    )
    full_fence_mgr.release(full_lease.leaseId)
    assert full_recovered.outcome == "valid_verdict"
    assert full_recovered.recovered_via_raw_json is True
    assert full_recovered.verdict is not None and full_recovered.verdict.verdict == "PASS"

    # F03: Contradictory PASS with P1 finding forces BLOCK without retry or degraded override.
    attempts = 0

    def _contradictory_then_clean(attempt: int) -> RawReviewerInvocation:
        nonlocal attempts
        attempts += 1
        if attempt == 1:
            return RawReviewerInvocation(
                structured_output={
                    "verdict": "PASS",
                    "tree": tree_sha,
                    "evidence": "Contradictory pass carrying P1.",
                    "findings": [
                        {
                            "severity": "P1",
                            "file": "src/auth.py",
                            "line": 42,
                            "title": "Missing signature check",
                        }
                    ],
                }
            )
        return RawReviewerInvocation(
            structured_output={
                "verdict": "PASS",
                "tree": tree_sha,
                "evidence": "Clean retry that would have lost P1.",
                "findings": [],
            }
        )

    forced_block = execute_reviewer_with_fallback(
        "third-reviewer",
        _contradictory_then_clean,
        artifacts_dir=tmp_path / "f03-artifacts",
        expected_tree=tree_sha,
        max_retries=1,
    )
    assert attempts == 1
    assert forced_block.outcome == "valid_verdict"
    assert forced_block.verdict is not None and forced_block.verdict.verdict == "BLOCK"
    assert len(forced_block.verdict.findings) == 1

    triad_res = arbitrate_reviews(
        [recovered, recovered, forced_block],
        mode="triad",
        deterministic_gate_green=True,
    )
    assert triad_res.decision == "BLOCK"
    assert triad_res.degraded_quorum is False

    # F11: Multiple PASS/BLOCK verdict-bearing JSON blocks or prose BLOCK + JSON PASS rejected.
    ambiguous_raw = (
        'Example:\n```json\n{"verdict": "BLOCK", "evidence": "example missing tree"}\n```\n'
        + json.dumps(
            {
                "verdict": "PASS",
                "tree": tree_sha,
                "evidence": "Real pass.",
                "findings": [],
            }
        )
    )
    with pytest.raises(ValueError, match="multiple PASS/BLOCK verdict-bearing"):
        extract_strict_review_verdict(ambiguous_raw, expected_tree=tree_sha)

    prose_conflict = "Verdict: **BLOCK**\n" + json.dumps(
        {"verdict": "PASS", "tree": tree_sha, "evidence": "Json says pass", "findings": []}
    )
    with pytest.raises(ValueError, match="prose signals BLOCK"):
        extract_strict_review_verdict(prose_conflict, expected_tree=tree_sha)

    # F15: Controller secret scrubbing and raw reviewer artifact redaction.
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_topsecret123456789")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_topsecret123456789012345")
    monkeypatch.setenv("STACKOS_TOKEN", "stk_topsecret123456789")
    assert "LINEAR_API_KEY" not in command_env()
    assert "STACKOS_TOKEN" not in command_env()
    with scrubbed_controller_secrets_scope():
        scrubbed_cli_env = subprocess_env_for_cli(sys.executable)
        assert "LINEAR_API_KEY" not in scrubbed_cli_env
        assert "GITHUB_TOKEN" not in scrubbed_cli_env
        assert "STACKOS_TOKEN" not in scrubbed_cli_env

    secret_token = "ghp_" + ("SecretTokenValue9876543210" * 2)
    leaking = execute_reviewer_with_fallback(
        "leaking-rev",
        lambda _a: RawReviewerInvocation(
            structured_output=None,
            raw_text=f"Error with Authorization: Bearer {secret_token}",
            error=f"Header leaked {secret_token}",
            exit_code=1,
        ),
        artifacts_dir=tmp_path / "f15-artifacts",
        expected_tree=tree_sha,
        max_retries=0,
    )
    raw_saved = Path(leaking.raw_artifact_paths[0]).read_text(encoding="utf-8")
    assert secret_token not in raw_saved


def test_round2_f04_f05_f12_corrupt_lease_child_group_retirement_and_fencing(
    tmp_path: Path,
) -> None:
    from stackos.headless.lease import (
        HeadlessExecutionFence,
        SliceLeaseCorruptError,
        read_active_lease_for_daemon,
    )
    from stackos.host_mcp.agent_execution import ManagedProcessControl

    # F04: Corrupt slice_leases.json fails closed in headless and daemon and preserves backup.
    corrupt_dir = tmp_path / "corrupt-state"
    corrupt_dir.mkdir()
    store_file = corrupt_dir / "slice_leases.json"
    store_file.write_text("{corrupt-json", encoding="utf-8")

    corrupt_mgr = SliceLeaseManager(corrupt_dir)
    with pytest.raises(SliceLeaseCorruptError):
        corrupt_mgr.inspect()
    with pytest.raises(SliceLeaseCorruptError):
        corrupt_mgr.acquire(issue_id="MYB-1", worktree_path=tmp_path)
    assert store_file.read_text(encoding="utf-8") == "{corrupt-json"
    assert list(corrupt_dir.glob("slice_leases.corrupt.*.json"))
    daemon_view = read_active_lease_for_daemon(corrupt_dir)
    assert daemon_view is not None and daemon_view.get("_corrupt_store") is True

    # F12: Stable hostId across DHCP hostname change and conservative `unknown` PID probe.
    dhcp_dir = tmp_path / "dhcp-state"
    mgr_a = SliceLeaseManager(
        dhcp_dir,
        hostname="MacBook.local",
        host_id="darwin-bootuuid:UUID-SAME",
        wake_grace_seconds=0.0,
        pid_probe_fn=lambda _p, _s: "unknown",
    )
    ls_a = mgr_a.acquire(issue_id="MYB-DHCP", worktree_path=tmp_path, pid=42424)
    mgr_b = SliceLeaseManager(
        dhcp_dir,
        hostname="MacBook-2.local",
        host_id="darwin-bootuuid:UUID-SAME",
        wake_grace_seconds=0.0,
        pid_probe_fn=lambda _p, _s: "unknown",
    )
    assert mgr_b.is_same_host(ls_a) is True
    unknown_reap = mgr_b.reap_if_stale()
    assert unknown_reap.reaped is False
    assert unknown_reap.reason == "unknown_pid_probe"

    # F05 & F12: Child process-group persistence, unretired survival block, and lost-lease fencing.
    fence_dir = tmp_path / "fence-state"
    fence_mgr = SliceLeaseManager(fence_dir, wake_grace_seconds=0.0)
    fence_lease = fence_mgr.acquire(issue_id="MYB-FENCE", worktree_path=tmp_path, pid=os.getpid())
    fence = HeadlessExecutionFence(fence_mgr, fence_lease.leaseId)

    ctrl = ManagedProcessControl()
    tok_box: list[str] = []
    ctrl._on_spawn = lambda: tok_box.append(fence.register_spawned_control("sleeper", ctrl))
    child = ctrl.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
    assert child.poll() is None
    assert len(fence_mgr.inspect()["active_lease"]["childGroups"]) == 1

    # Simulate external lease loss while heartbeat monitor is running -> fences child group!
    with LeaseHeartbeatMonitor(
        fence_mgr,
        "different-lease-id",
        interval_seconds=0.02,
        on_lease_lost=fence.fence_lost_lease,
    ) as hb:
        hb.lost_event.wait(timeout=1.5)
    assert hb.lost_event.is_set()
    assert ctrl.retirement_status() == "stopped"
    fence.retire_control(tok_box[0], ctrl, cancel=True)
    fence_mgr.release(fence_lease.leaseId)

    # Unretired child group blocks both reaper and release().
    surv_dir = tmp_path / "surv-state"
    dead_ctrl_mgr = SliceLeaseManager(
        surv_dir,
        hostname="mac.local",
        wake_grace_seconds=0.0,
        pid_probe_fn=lambda _p, _s: "dead",
        child_observer_fn=lambda _rec: "surviving_native_group",
    )
    surv_lease = dead_ctrl_mgr.acquire(issue_id="MYB-SURV", worktree_path=tmp_path, pid=55555)
    dead_ctrl_mgr.register_child_group(
        surv_lease.leaseId,
        {"token": "t1", "pid": 55556, "pgid": 55556, "started": "Wed Dec 30", "retired": False},
    )
    blocked_reap = dead_ctrl_mgr.reap_if_stale()
    assert blocked_reap.reaped is False
    assert blocked_reap.reason == "unretired_child_group:surviving_native_group"
    with pytest.raises(SliceLeaseConflictError, match="retirement unconfirmed"):
        dead_ctrl_mgr.release(surv_lease.leaseId)


def test_round2_f07_f08_f09_f14_jail_owner_cursor_bindings_and_preset_digests(
    tmp_path: Path,
) -> None:
    from stackos.headless.jail import snapshot_protected_control_state
    from stackos.headless.linear_bus import evaluate_parked_issue_resume
    from stackos.headless.presets import canonical_preset_digests

    repo = _init_repo_with_origin(
        tmp_path,
        "gov-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.34 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    (repo / ".gitignore").write_text("*.ignored_secret\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "ignore secrets")
    _git(repo, "push", "origin", "main")
    base_sha = _git(repo, "rev-parse", "HEAD")

    wt = repo / ".worktrees" / "MYB-801"
    _git(repo, "worktree", "add", "-b", "stackos/MYB-801", str(wt), base_sha)
    baseline = snapshot_protected_control_state(wt)

    # F07: .codex/agents/* cannot be unlocked even by explicit glob + allow_protected_writes=True.
    (wt / ".codex" / "agents" / "delivery.toml").write_text("hacked = true\n", encoding="utf-8")
    codex_check = check_write_scope(
        wt,
        base_sha,
        allowed_write_globs=(".codex/agents/**", "**"),
        allow_protected_writes=True,
        baseline_control_snapshot=baseline,
    )
    assert codex_check.ok is False
    assert ".codex/agents/delivery.toml" in codex_check.protected_violations
    _git(wt, "checkout", "--", ".codex/agents/delivery.toml")

    # F07: Gitignored untracked files and git hook tampering are caught.
    (wt / "src" / "payload.ignored_secret").write_text("exfiltrated\n", encoding="utf-8")
    ignored_check = check_write_scope(
        wt,
        base_sha,
        allowed_write_globs=("src/*.py",),
        baseline_control_snapshot=baseline,
    )
    assert ignored_check.ok is False
    assert "src/payload.ignored_secret" in ignored_check.unauthorized_files
    (wt / "src" / "payload.ignored_secret").unlink()

    git_dir = (wt / _git(wt, "rev-parse", "--git-dir")).resolve()
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_file = hooks_dir / "pre-commit"
    hook_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hook_check = check_write_scope(wt, base_sha, baseline_control_snapshot=baseline)
    assert hook_check.ok is False
    assert any(v.endswith("hooks/pre-commit") for v in hook_check.protected_violations)
    hook_file.unlink()

    # F08: Authorized owner validation and non-replaying consumption cursor.
    issue_payload: dict[str, Any] = {
        "id": "iss-801",
        "identifier": "MYB-801",
        "creator": {"id": "owner-1", "name": "Adi", "email": "owner@example.org"},
        "labels": {"nodes": []},
        "comments": {
            "nodes": [
                {
                    "id": "cmt-stranger",
                    "body": "Ship it!",
                    "createdAt": "2026-12-30T12:05:00+00:00",
                    "user": {"id": "stranger-9", "name": "Rando", "email": "r@example.org"},
                }
            ]
        },
    }
    unauthorized_resume = evaluate_parked_issue_resume(
        issue_payload, parked_at_iso="2026-12-30T12:00:00+00:00"
    )
    assert unauthorized_resume.ready_to_resume is False

    issue_payload["comments"]["nodes"].append(
        {
            "id": "cmt-owner-1",
            "body": "Approved scope change.",
            "createdAt": "2026-12-30T12:06:00+00:00",
            "user": {"id": "owner-1", "name": "Adi", "email": "owner@example.org"},
        }
    )
    valid_resume = evaluate_parked_issue_resume(
        issue_payload, parked_at_iso="2026-12-30T12:00:00+00:00"
    )
    assert valid_resume.ready_to_resume is True
    assert valid_resume.owner_reply_id == "cmt-owner-1"

    replayed_resume = evaluate_parked_issue_resume(
        issue_payload,
        parked_at_iso="2026-12-30T12:00:00+00:00",
        consumed_comment_ids={"cmt-owner-1"},
    )
    assert replayed_resume.ready_to_resume is False

    # Fail closed when issue has neither creator/assignee nor STACKOS_LINEAR_OWNER_IDS.
    ownerless_issue = {
        "id": "iss-802",
        "identifier": "MYB-802",
        "labels": {"nodes": []},
        "comments": {
            "nodes": [
                {
                    "id": "cmt-anyone",
                    "body": "Proceed",
                    "createdAt": "2026-12-30T12:10:00+00:00",
                    "user": {"id": "u-anyone", "name": "Anyone"},
                }
            ]
        },
    }
    assert (
        evaluate_parked_issue_resume(
            ownerless_issue, parked_at_iso="2026-12-30T12:00:00+00:00"
        ).ready_to_resume
        is False
    )

    # Interrupted claim resumption: in-progress claim survives mid-delivery crash and resumes,
    # then transitions to completed so subsequent polls never replay it.
    from stackos.headless.runner import (
        _claim_owner_reply,
        _complete_owner_reply_claim,
        _read_owner_reply_cursor,
    )

    claim_logs = tmp_path / "claim-logs"
    _claim_owner_reply(
        claim_logs,
        issue_id="MYB-801",
        comment_id="cmt-owner-1",
        authorized_owner_id="owner-1",
        reply_body="Approved scope change.",
        lease_id="dead-lease-1",
    )
    mid_cursor = _read_owner_reply_cursor(claim_logs)
    assert mid_cursor["active_claim"]["comment_id"] == "cmt-owner-1"
    assert "cmt-owner-1" not in mid_cursor["consumed_comment_ids"]
    _complete_owner_reply_claim(claim_logs, issue_id="MYB-801", comment_id="cmt-owner-1")
    done_cursor = _read_owner_reply_cursor(claim_logs)
    assert done_cursor["active_claim"] is None
    assert "cmt-owner-1" in done_cursor["consumed_comment_ids"]

    # F09: Explicit projectId or name match with mismatched WorkspaceBinding fails closed.
    other_dir = tmp_path / "other-checkout"
    other_dir.mkdir()
    settings = Settings(data_dir=tmp_path / "f09-data", state_dir=tmp_path / "f09-state")
    settings.ensure_dirs()
    engine = create_engine(f"sqlite:///{settings.db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            Project(
                id=17,
                slug="govrepo",
                name="govRepo",
                domain="gov.local",
                locale="en-US",
                is_active=True,
                primary_workspace_binding_id=17,
            )
        )
        session.add(
            WorkspaceBinding(
                id=17,
                project_id=17,
                repo_fingerprint="fp-17",
                git_remote_url=f"git@{_GH_HOST}:org/other.git",
                normalized_repo_name="other",
                last_known_root=str(other_dir),
            )
        )
        session.commit()

    cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        f'repos:\n  govRepo:\n    path: "{repo}"\n    projectId: 17\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="workspace binding does not match"):
        load_repo_contracts(home=tmp_path, settings=settings)

    cfg.write_text(f'repos:\n  govRepo: "{repo}"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="matches 'govRepo' by name, but its workspace binding"):
        load_repo_contracts(home=tmp_path, settings=settings)
    engine.dispose()

    # F14: Preset SHA-256 verification catches digest mismatch and passes matching canonical digest.
    store_dir = tmp_path / "f14-store"
    (store_dir / "stackos.sdlc.delivery").mkdir(parents=True)
    (store_dir / "stackos.sdlc.delivery" / "0.7.34.yaml").write_text(
        "key: stackos.sdlc.delivery\nversion: 0.7.34\nname: Delivery 34\n",
        encoding="utf-8",
    )
    resolver = VersionedPresetResolver(
        settings=Settings(data_dir=tmp_path / "clean-d", state_dir=tmp_path / "clean-s"),
        preset_store_dir=store_dir,
        stackos_repo_root=tmp_path,
    )
    good_payload = {"key": "stackos.sdlc.delivery", "version": "0.7.34", "name": "Delivery 34"}
    valid_sha, _ = canonical_preset_digests(good_payload)
    ok_pin = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.7.34", "delivery.toml", sha256=valid_sha)
    )
    assert ok_pin.hard_stop is False

    bad_pin = resolver.resolve_pin(
        RepoPresetPin("stackos.sdlc.delivery", "0.7.34", "delivery.toml", sha256="f" * 64)
    )
    assert bad_pin.hard_stop is True
    assert bad_pin.code == "PRESET_DIGEST_MISMATCH"


def test_round3_f08_lease_bound_cursor_contender_race_and_scoped_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.headless.linear_bus import LinearBusError
    from stackos.headless.runner import (
        _read_consumed_owner_reply_ids,
        _read_owner_reply_cursor,
        run_preflight,
    )

    repo = _init_repo_with_origin(
        tmp_path,
        "scoped-repo",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    unconnected_dir = tmp_path / "unconnected-sibling"
    unconnected_dir.mkdir(mode=0o000)

    try:
        cfg = tmp_path / ".config" / "stackos" / "repos.yaml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            "repos:\n"
            "  scopedRepo:\n"
            f'    path: "{repo}"\n'
            f'    gateCommand: ["{sys.executable}", "-c", "print(\'ok\')"]\n'
            f'  unconnectedSibling: "{unconnected_dir}"\n',
            encoding="utf-8",
        )
        settings = Settings(data_dir=tmp_path / "r3-data", state_dir=tmp_path / "r3-state")
        settings.ensure_dirs()
        monkeypatch.setenv("LINEAR_API_KEY", "lin_offline_probe")

        # Scoped preflight --project scopedRepo succeeds without probing unconnectedSibling/.git.
        report = run_preflight(
            project_selector="scopedRepo",
            settings=settings,
            skip_network=True,
            home=tmp_path,
        )
        assert report.ok is True
        assert [r["name"] for r in report.repositories] == ["scopedRepo"]

        state_catalog = [
            {"id": "st-todo", "name": "Todo", "type": "unstarted"},
            {"id": "st-prog", "name": "In Progress", "type": "started"},
            {"id": "st-rev", "name": "In Review", "type": "started"},
        ]
        label_catalog = [
            {"id": "lbl-q", "name": "stackos"},
            {"id": "lbl-owner", "name": "needs-owner"},
        ]

        def _make_linear_for_issue(
            issue_doc: dict[str, Any],
            *,
            on_fetch_issue: Callable[[int], None] | None = None,
        ) -> LinearHeadlessClient:
            fetch_count = 0

            def _handler(req: httpx.Request) -> httpx.Response:
                nonlocal fetch_count
                body = json.loads(req.content.decode("utf-8"))
                q = body["query"]
                v = body.get("variables") or {}
                if "query StackOSHeadlessIssue(" in q:
                    fetch_count += 1
                    if on_fetch_issue is not None:
                        on_fetch_issue(fetch_count)
                    return httpx.Response(200, json={"data": {"issues": {"nodes": [issue_doc]}}})
                if "StackOSHeadlessTeamMeta" in q:
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "team": {
                                    "id": "team-myb",
                                    "key": "MYB",
                                    "name": "MYB",
                                    "states": {"nodes": state_catalog},
                                    "labels": {"nodes": label_catalog},
                                },
                                "issueLabels": {"nodes": label_catalog},
                            }
                        },
                    )
                if "StackOSHeadlessIssueUpdate" in q:
                    inp = v["input"]
                    if "stateId" in inp:
                        issue_doc["state"] = next(
                            s for s in state_catalog if s["id"] == inp["stateId"]
                        )
                    return httpx.Response(
                        200,
                        json={"data": {"issueUpdate": {"success": True, "issue": issue_doc}}},
                    )
                if "StackOSHeadlessCommentCreate" in q:
                    cid = f"cmt-post-{len(issue_doc['comments']['nodes']) + 1}"
                    now_str = datetime.now(tz=UTC).isoformat()
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "commentCreate": {
                                    "success": True,
                                    "comment": {"id": cid, "createdAt": now_str},
                                }
                            }
                        },
                    )
                if "StackOSHeadlessQueue" in q:
                    return httpx.Response(200, json={"data": {"issues": {"nodes": []}}})
                raise AssertionError(f"Unexpected GraphQL query: {q}")

            return LinearHeadlessClient(
                api_key="lin_test",
                transport=httpx.MockTransport(_handler),
            )

        # -------------------------------------------------------------------
        # Test A: Concurrent contender race (Process A holds SliceLease +
        # claims cmt-reply-1 under lease_A; Process B watch_once hits
        # SliceLeaseConflictError -> does NOT burn cmt-reply-1 or clobber
        # lease_A's active_claim, and Process A completes cleanly).
        # -------------------------------------------------------------------
        logs_a = repo / ".stackos" / "runs" / "MYB-910"
        logs_a.mkdir(parents=True)
        (logs_a / "parked.json").write_text(
            json.dumps(
                {
                    "issue_id": "MYB-910",
                    "status": "needs_owner",
                    "parked_at": "2026-12-30T12:00:00+00:00",
                    "bot_comment_id": "cmt-bot-a",
                    "reason": "Blocked",
                }
            ),
            encoding="utf-8",
        )
        issue_a: dict[str, Any] = {
            "id": "u-910",
            "identifier": "MYB-910",
            "title": "Concurrent contender safety",
            "description": "Repo: scopedRepo",
            "creator": {"id": "owner-1", "name": "Adi", "email": "adi@example.org"},
            "state": {"id": "st-todo", "name": "Todo", "type": "unstarted"},
            "team": {"id": "team-myb", "key": "MYB", "name": "MYB"},
            "labels": {"nodes": [{"id": "lbl-q", "name": "stackos"}]},
            "comments": {
                "nodes": [
                    {
                        "id": "cmt-reply-1",
                        "body": "Ship MYB-910.",
                        "createdAt": "2026-12-30T12:05:00+00:00",
                        "user": {"id": "owner-1", "name": "Adi", "email": "adi@example.org"},
                    }
                ]
            },
        }
        linear_a = _make_linear_for_issue(issue_a)

        b_passed_initial_inspect = threading.Event()
        a_claimed_under_lease = threading.Event()
        b_finished_conflict = threading.Event()

        def _on_b_fetch(n: int) -> None:
            if n == 1:
                # B passed watch_once's initial idle lease check; let A acquire lease_A & claim!
                b_passed_initial_inspect.set()
                assert a_claimed_under_lease.wait(timeout=10.0)

        linear_b = _make_linear_for_issue(issue_a, on_fetch_issue=_on_b_fetch)
        lease_a_box: list[str] = []

        def _builder_a(_c: Any, wt: Path, _prompt: dict[str, Any]) -> dict[str, Any]:
            active = SliceLeaseManager(Path(settings.state_dir)).inspect()["active_lease"]
            assert isinstance(active, dict)
            lease_a_box.append(str(active["leaseId"]))
            cur = _read_owner_reply_cursor(logs_a)
            assert isinstance(cur["active_claim"], dict)
            assert cur["active_claim"]["lease_id"] == active["leaseId"]
            assert "cmt-reply-1" not in cur["consumed_comment_ids"]
            a_claimed_under_lease.set()
            # Wait for concurrent contender B to hit SliceLeaseConflictError while A holds lease_A.
            assert b_finished_conflict.wait(timeout=10.0)
            # Run a real cross-process contender (separate OS PID) hitting SliceLeaseConflictError.
            data_str = str(settings.data_dir)
            state_str = str(settings.state_dir)
            home_str = str(tmp_path)
            sub_script = (
                "import httpx, json\n"
                "from pathlib import Path\n"
                "from stackos.config import Settings\n"
                "from stackos.headless.lease import SliceLeaseConflictError\n"
                "from stackos.headless.linear_bus import LinearHeadlessClient\n"
                "from stackos.headless.runner import deliver_issue, watch_once\n"
                f"issue_doc = json.loads({json.dumps(issue_a)!r})\n"
                "def _h(req):\n"
                "    q = json.loads(req.content.decode())['query']\n"
                "    nodes = [] if 'StackOSHeadlessQueue' in q else [issue_doc]\n"
                "    return httpx.Response(200, json={'data': {'issues': {'nodes': nodes}}})\n"
                "lin = LinearHeadlessClient(\n"
                "    api_key='lin_sub', transport=httpx.MockTransport(_h)\n"
                ")\n"
                f"st = Settings(data_dir=Path({data_str!r}), state_dir=Path({state_str!r}))\n"
                "try:\n"
                "    deliver_issue(\n"
                "        'MYB-910',\n"
                "        project_selector='scopedRepo',\n"
                "        owner_reply='Ship MYB-910.',\n"
                "        owner_reply_id='cmt-reply-1',\n"
                "        owner_author_id='owner-1',\n"
                "        settings=st,\n"
                "        linear_client=lin,\n"
                "        fetch_remote=False,\n"
                f"        home=Path({home_str!r}),\n"
                "    )\n"
                "except SliceLeaseConflictError:\n"
                "    pass\n"
                "else:\n"
                "    raise SystemExit(2)\n"
                "tick = watch_once(\n"
                "    project_selector='scopedRepo',\n"
                "    settings=st,\n"
                "    linear_client=lin,\n"
                f"    home=Path({home_str!r}),\n"
                ")\n"
                "assert tick['action'] == 'busy'\n"
            )
            sub_proc = subprocess.run(
                [sys.executable, "-c", sub_script],
                cwd=Path(__file__).resolve().parents[2],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            assert sub_proc.returncode == 0, sub_proc.stderr
            # Verify neither contender consumed cmt-reply-1 nor altered lease_A's active_claim!
            cur_after_b = _read_owner_reply_cursor(logs_a)
            assert isinstance(cur_after_b["active_claim"], dict)
            assert cur_after_b["active_claim"]["lease_id"] == active["leaseId"]
            assert "cmt-reply-1" not in cur_after_b["consumed_comment_ids"]
            (wt / "src" / "app.py").write_text("VALUE = 910\n", encoding="utf-8")
            return {"status": "ready", "summary": "Built MYB-910"}

        def _reviewers_ok(
            _c: Any, _wt: Path, _mode: Any, ctx: dict[str, Any]
        ) -> list[tuple[str, Any]]:
            return [
                (
                    "carbon-high",
                    lambda _a: RawReviewerInvocation(
                        structured_output={
                            "verdict": "PASS",
                            "tree": ctx["candidate_tree_sha"],
                            "evidence": "Verified.",
                            "findings": [],
                        }
                    ),
                )
            ]

        a_outcome_box: list[Any] = []
        a_err_box: list[BaseException] = []

        def _run_process_a() -> None:
            assert b_passed_initial_inspect.wait(timeout=10.0)
            try:
                out = deliver_issue(
                    "MYB-910",
                    project_selector="scopedRepo",
                    owner_reply="Ship MYB-910.",
                    owner_reply_id="cmt-reply-1",
                    owner_author_id="owner-1",
                    settings=settings,
                    linear_client=linear_a,
                    fetch_remote=False,
                    builder_fn=_builder_a,
                    reviewer_factory=_reviewers_ok,
                    publish_fn=lambda *_a, **_k: f"https://{_GH_HOST}/org/scoped-repo/pull/910",
                    home=tmp_path,
                )
                a_outcome_box.append(out)
            except BaseException as exc:  # pragma: no cover
                a_err_box.append(exc)
                a_claimed_under_lease.set()

        thread_a = threading.Thread(target=_run_process_a, daemon=True)
        thread_a.start()

        # Contender B enters watch_once when lease is initially vacant, then hits
        # SliceLeaseConflictError inside deliver_issue after A acquires lease_A
        # (or sees live_lease busy check before dispatch; test direct deliver_fn race too!).
        with pytest.raises(SliceLeaseConflictError):
            watch_once(
                project_selector="scopedRepo",
                settings=settings,
                linear_client=linear_b,
                deliver_fn=lambda issue_id, **kw: deliver_issue(issue_id, **kw, fetch_remote=False),
                home=tmp_path,
            )
        b_finished_conflict.set()
        thread_a.join(timeout=15.0)

        assert not a_err_box, f"Process A unexpectedly failed: {a_err_box}"
        assert len(a_outcome_box) == 1
        assert a_outcome_box[0].status == "published_draft_pr"
        final_cur_a = _read_owner_reply_cursor(logs_a)
        assert final_cur_a["active_claim"] is None
        assert "cmt-reply-1" in final_cur_a["consumed_comment_ids"]
        assert final_cur_a["claims"]["cmt-reply-1"]["lease_id"] == lease_a_box[0]
        assert final_cur_a["claims"]["cmt-reply-1"]["status"] == "completed"
        assert (logs_a / "consumed-owner-replies.json.lock").is_file()

        # -------------------------------------------------------------------
        # Test B: Single-watcher pre-lease SliceLeaseConflictError (busy slice)
        # AND transient pre-lease LinearBusError leave cmt-reply-1 unconsumed
        # so the next watch_once tick succeeds cleanly!
        # -------------------------------------------------------------------
        logs_b = repo / ".stackos" / "runs" / "MYB-920"
        logs_b.mkdir(parents=True)
        (logs_b / "parked.json").write_text(
            json.dumps(
                {
                    "issue_id": "MYB-920",
                    "status": "needs_owner",
                    "parked_at": "2026-12-30T12:00:00+00:00",
                    "bot_comment_id": "cmt-bot-b",
                    "reason": "Blocked",
                }
            ),
            encoding="utf-8",
        )
        issue_b: dict[str, Any] = {
            "id": "u-920",
            "identifier": "MYB-920",
            "title": "Transient pre-lease retry",
            "description": "Repo: scopedRepo",
            "creator": {"id": "owner-1", "name": "Adi", "email": "adi@example.org"},
            "state": {"id": "st-todo", "name": "Todo", "type": "unstarted"},
            "team": {"id": "team-myb", "key": "MYB", "name": "MYB"},
            "labels": {"nodes": [{"id": "lbl-q", "name": "stackos"}]},
            "comments": {
                "nodes": [
                    {
                        "id": "cmt-reply-1",
                        "body": "Retry cleanly after transient fault.",
                        "createdAt": "2026-12-30T12:06:00+00:00",
                        "user": {"id": "owner-1", "name": "Adi", "email": "adi@example.org"},
                    }
                ]
            },
        }

        # B1: Busy SliceLease acquired between watch_once inspect() and deliver_issue acquire().
        busy_lease_holder: list[Any] = []
        lease_mgr = SliceLeaseManager(Path(settings.state_dir))

        def _inject_busy_slice(n: int) -> None:
            if n == 1:
                busy_lease_holder.append(
                    lease_mgr.acquire(
                        issue_id="MYB-OTHER",
                        worktree_path=repo / ".worktrees" / "MYB-OTHER",
                        repo_path=repo,
                        pid=os.getpid(),
                    )
                )

        linear_busy = _make_linear_for_issue(issue_b, on_fetch_issue=_inject_busy_slice)
        try:
            with pytest.raises(SliceLeaseConflictError):
                watch_once(
                    project_selector="scopedRepo",
                    settings=settings,
                    linear_client=linear_busy,
                    home=tmp_path,
                )
        finally:
            for held in busy_lease_holder:
                lease_mgr.release(held.leaseId)

        assert "cmt-reply-1" not in _read_consumed_owner_reply_ids(logs_b)
        assert _read_owner_reply_cursor(logs_b)["active_claim"] is None

        # B2: Transient LinearBusError on deliver_issue's pre-lease fetch_issue (fetch #2).
        def _inject_transient_linear_err(n: int) -> None:
            if n == 2:
                raise LinearBusError("Linear GraphQL transport failed: transient timeout")

        linear_flaky = _make_linear_for_issue(issue_b, on_fetch_issue=_inject_transient_linear_err)
        with pytest.raises(LinearBusError, match="transient timeout"):
            watch_once(
                project_selector="scopedRepo",
                settings=settings,
                linear_client=linear_flaky,
                home=tmp_path,
            )

        assert "cmt-reply-1" not in _read_consumed_owner_reply_ids(logs_b)
        assert _read_owner_reply_cursor(logs_b)["active_claim"] is None
        assert (logs_b / "parked.json").is_file()

        # B2b: Pre-builder transient LinearBusError after lease acquisition releases claim cleanly.
        fail_once_transition = [True]
        orig_transition = LinearHeadlessClient.transition_issue_state

        def _flaky_transition(
            self_lin: LinearHeadlessClient, iss: dict[str, Any], target: str
        ) -> None:
            if fail_once_transition[0] and target == "In Progress":
                fail_once_transition[0] = False
                raise LinearBusError("Linear transition failed before builder dispatch")
            orig_transition(self_lin, iss, target)

        monkeypatch.setattr(LinearHeadlessClient, "transition_issue_state", _flaky_transition)
        try:
            with pytest.raises(LinearBusError, match="before builder dispatch"):
                watch_once(
                    project_selector="scopedRepo",
                    settings=settings,
                    linear_client=_make_linear_for_issue(issue_b),
                    deliver_fn=lambda issue_id, **kw: deliver_issue(
                        issue_id, **kw, fetch_remote=False
                    ),
                    home=tmp_path,
                )
        finally:
            monkeypatch.setattr(LinearHeadlessClient, "transition_issue_state", orig_transition)

        assert "cmt-reply-1" not in _read_consumed_owner_reply_ids(logs_b)
        assert _read_owner_reply_cursor(logs_b)["active_claim"] is None
        assert (logs_b / "parked.json").is_file()

        # B3: Next watch_once poll tick succeeds cleanly!
        def _builder_b(_c: Any, wt: Path, _p: dict[str, Any]) -> dict[str, Any]:
            (wt / "src" / "app.py").write_text("VALUE = 920\n", encoding="utf-8")
            return {"status": "ready", "summary": "Built MYB-920"}

        linear_healthy = _make_linear_for_issue(issue_b)
        recovered_tick = watch_once(
            project_selector="scopedRepo",
            settings=settings,
            linear_client=linear_healthy,
            deliver_fn=lambda issue_id, **kw: deliver_issue(
                issue_id,
                **kw,
                fetch_remote=False,
                builder_fn=_builder_b,
                reviewer_factory=_reviewers_ok,
                publish_fn=lambda *_a, **_k: f"https://{_GH_HOST}/org/scoped-repo/pull/920",
            ),
            home=tmp_path,
        )
        assert recovered_tick["action"] == "resumed_parked"
        assert recovered_tick["outcome"]["status"] == "published_draft_pr"
        assert "cmt-reply-1" in _read_consumed_owner_reply_ids(logs_b)
        assert not (logs_b / "parked.json").exists()
    finally:
        unconnected_dir.chmod(0o700)


def test_linear_queue_filter_avoids_invalid_not_and_resolves_generic_gate_fallbacks(
    tmp_path: Path,
) -> None:
    from stackos.headless.config import _derive_default_gate_command

    # 1. Verify Linear IssueFilter never uses `not` (rejected by Linear GraphQL HTTP 400).
    captured_filters: list[dict[str, Any]] = []

    def _strict_filter_transport(req: httpx.Request) -> httpx.Response:
        payload = json.loads(req.content.decode("utf-8"))
        flt = (payload.get("variables") or {}).get("filter") or {}
        assert "not" not in flt
        for clause in flt.get("and") or []:
            assert "not" not in clause
        captured_filters.append(flt)
        return httpx.Response(200, json={"data": {"issues": {"nodes": []}}})

    client = LinearHeadlessClient(
        api_key="lin_test",
        transport=httpx.MockTransport(_strict_filter_transport),
    )
    assert client.list_queue_candidates(queue_label="stackos", owner_label="needs-owner") == []
    assert captured_filters[0]["and"] == [
        {"labels": {"some": {"name": {"eqIgnoreCase": "stackos"}}}},
        {"labels": {"every": {"name": {"neqIgnoreCase": "needs-owner"}}}},
    ]

    # 2. Verify generic pytest marker fallback and unconfigured stdlib repo returning None.
    plain_repo = tmp_path / "plain-repo"
    plain_repo.mkdir(parents=True)
    assert _derive_default_gate_command(plain_repo) is None

    pytest_ini_repo = tmp_path / "pytest-ini-repo"
    pytest_ini_repo.mkdir(parents=True)
    (pytest_ini_repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    assert _derive_default_gate_command(pytest_ini_repo) == ("pytest", "-q")


def test_codex_strict_output_schemas_require_all_properties(
    tmp_path: Path,
) -> None:
    from stackos.headless.review import (
        STRICT_REVIEW_OUTPUT_JSON_SCHEMA,
        validate_review_verdict_dict,
    )
    from stackos.headless.runner import _BUILDER_OUTPUT_SCHEMA

    unsupported_strict_keywords = {
        "allOf",
        "not",
        "dependentRequired",
        "dependentSchemas",
        "if",
        "then",
        "else",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "minItems",
        "maxItems",
        "uniqueItems",
    }

    def _assert_openai_strict_schema(schema: dict[str, Any]) -> None:
        assert schema.get("type") == "object"
        assert "anyOf" not in schema

        def _walk(node: Any, path: str) -> None:
            if not isinstance(node, dict):
                return
            forbidden = unsupported_strict_keywords & set(node.keys())
            assert not forbidden, f"{path} uses unsupported strict keyword(s): {sorted(forbidden)}"
            props = node.get("properties")
            if node.get("type") == "object" or isinstance(props, dict):
                assert isinstance(props, dict), f"{path} object missing properties"
                assert node.get("additionalProperties") is False, (
                    f"{path} must set additionalProperties=False"
                )
                req = node.get("required")
                assert isinstance(req, list), f"{path} missing required list"
                assert set(req) == set(props.keys()), (
                    f"{path} required {sorted(req)} != properties {sorted(props.keys())}"
                )
                for key, child in props.items():
                    _walk(child, f"{path}.properties.{key}")
            if "items" in node:
                _walk(node["items"], f"{path}.items")
            for idx, branch in enumerate(node.get("anyOf") or []):
                _walk(branch, f"{path}.anyOf[{idx}]")
            for def_name, def_node in (node.get("$defs") or {}).items():
                _walk(def_node, f"{path}.$defs.{def_name}")

        _walk(schema, "#")

    _assert_openai_strict_schema(_BUILDER_OUTPUT_SCHEMA)
    _assert_openai_strict_schema(STRICT_REVIEW_OUTPUT_JSON_SCHEMA)

    # Verify strict payloads validate cleanly through both jsonschema and ReviewVerdict.
    from jsonschema import validate as js_validate

    ready_payload = {
        "status": "ready",
        "summary": "Implemented slice cleanly.",
        "blocker_question": None,
        "recommendation": None,
    }
    js_validate(ready_payload, _BUILDER_OUTPUT_SCHEMA)

    tree_sha = "b" * 40
    strict_review_payload = {
        "verdict": "PASS",
        "tree": tree_sha,
        "evidence": "Verified diff and deterministic gate receipt.",
        "findings": [
            {
                "severity": "P2",
                "file": "src/app.py",
                "line": 10,
                "title": "Minor naming note",
                "detail": "",
                "suggested_fix": None,
            }
        ],
    }
    js_validate(strict_review_payload, STRICT_REVIEW_OUTPUT_JSON_SCHEMA)
    parsed = validate_review_verdict_dict(strict_review_payload, expected_tree=tree_sha)
    assert parsed.verdict == "PASS"
    assert parsed.tree == tree_sha
