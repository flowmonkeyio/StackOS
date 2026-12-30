"""Deterministic unit tests for StackOS Native Headless Delivery Runner & Lease Hardening."""

from __future__ import annotations

import json
import os
import subprocess
import sys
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
from stackos.db.models import Project, ProjectSetupReceipt, TaskTracker, WorkspaceBinding
from stackos.headless.config import (
    RepoPresetPin,
    filter_contracts_by_project,
    load_repo_contracts,
    select_repo_contract_for_issue,
)
from stackos.headless.jail import check_write_scope, run_deterministic_gate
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
)
from stackos.headless.runner import deliver_issue, watch_once
from stackos.host_mcp.adapters.antigravity_execution import extract_terminal_response_text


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
            git_remote_url="git@github.com:justguy/myBrickStack.git",
            normalized_repo_name="myBrickStack",
            last_known_root=str(mybrickstack_repo),
        )
        wb48 = WorkspaceBinding(
            id=48,
            project_id=18,
            repo_fingerprint="path:48",
            git_remote_url="git@github.com:justguy/FormABrick.git",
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
                    "init": {"cwd": str(tmp_path), "permission_mode": "request-review"},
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

    recovered = execute_reviewer_with_fallback(
        "carbon-high",
        lambda _attempt: RawReviewerInvocation(
            structured_output=None,
            raw_text=raw_resp,
            error="Invalid Antigravity result: missing native structured_output.",
            exit_code=0,
            thread_id="conv-1",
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
        RepoPresetPin("stackos.sdlc.delivery", "0.7.33", ".codex/agents/formabrick-delivery.toml")
    )
    assert r_33.hard_stop is False
    assert r_33.resolved_from == "project_setup_receipt"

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
    sample_pr_url = "https://github.com/example/project/pull/42"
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
        "state": {"id": "st-todo", "name": "Todo", "type": "unstarted"},
        "team": {"id": "team-myb", "key": "MYB", "name": "MYB"},
        "project": {"id": "proj-17", "name": "myBrickStack"},
        "labels": {"nodes": [{"id": "lbl-q", "name": "stackos"}]},
        "comments": {"nodes": []},
    }
    label_catalog = [
        {"id": "lbl-q", "name": "stackos"},
        {"id": "lbl-owner", "name": "needs-owner"},
    ]
    state_catalog = [
        {"id": "st-todo", "name": "Todo", "type": "unstarted"},
        {"id": "st-prog", "name": "In Progress", "type": "started"},
        {"id": "st-rev", "name": "In Review", "type": "started"},
    ]

    def _linear_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        q = body["query"]
        v = body.get("variables") or {}
        if "query StackOSHeadlessIssue(" in q:
            return httpx.Response(200, json={"data": {"issues": {"nodes": [issue_state]}}})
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
            return httpx.Response(200, json={"data": {"issues": {"nodes": [issue_state]}}})
        raise AssertionError(f"Unexpected GraphQL query: {q}")

    linear = LinearHeadlessClient(
        api_key="lin_api_test_token",
        transport=httpx.MockTransport(_linear_handler),
    )

    first_outcome = deliver_issue(
        "MYB-325",
        settings=settings,
        linear_client=linear,
        home=tmp_path,
        fetch_remote=False,
        builder_fn=lambda _c, _wt, _p: {
            "status": "blocked",
            "summary": "Clarify fallback retry cap",
            "blocker_question": "Should Carbon High retry once or twice?",
            "recommendation": "Use 1 automatic retry per Phase 3.",
        },
    )
    assert first_outcome.status == "escalated_needs_owner"
    assert any(n["name"] == "needs-owner" for n in issue_state["labels"]["nodes"])
    assert "### StackOS Decision Card" in issue_state["comments"]["nodes"][-1]["body"]

    idle_tick = watch_once(settings=settings, linear_client=linear, home=tmp_path)
    assert idle_tick["action"] == "idle"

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
