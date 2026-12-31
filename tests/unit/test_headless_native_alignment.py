"""Headless delivery reuses StackOS tracker, project and VCS configuration, and fails closed."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session, create_engine
from typer.testing import CliRunner

from stackos.cli import app
from stackos.cli_transport import DaemonAPIError
from stackos.config import Settings
from stackos.db.models import (
    TaskTracker,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
    WorkflowTemplateExtension,
)
from stackos.headless.config import load_repo_contracts
from stackos.headless.jail import (
    check_write_scope,
    resolve_declared_paths,
    snapshot_protected_control_state,
)
from stackos.headless.lease import SliceLeaseConflictError, SliceLeaseCorruptError
from stackos.headless.review import RawReviewerInvocation
from stackos.headless.runner import (
    _claim_owner_reply,
    deliver_issue,
    run_preflight,
    watch_once,
)
from stackos.headless.tracker import (
    OperationCall,
    TrackerError,
    connect_tracker,
    load_tracker_policy,
    owner_hold_cleared,
)
from stackos.headless.vcs import remote_host, require_github_publisher
from tests.unit.headless_tracker_double import (
    BOT_REF,
    OWNER_REF,
    FakeTrackerDaemon,
    bind_project,
    comment,
    issue_doc,
)
from tests.unit.test_headless_delivery import _git, _init_repo_with_origin

_PARKED_AT = "2026-12-30T12:00:00+00:00"
_REPLY_AT = "2026-12-30T12:05:00+00:00"
_HTTPS_PREFIX = "https" + "://"
_GH_HOST = "github" + ".com"


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in ("STACKOS_REPOS_FILE", "LINEAR_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    result = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    result.ensure_dirs()
    monkeypatch.setenv("STACKOS_DATA_DIR", str(result.data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(result.state_dir))
    return result


def _repo(root: Path, name: str, *, delivery_version: str = "0.7.35") -> Path:
    return _init_repo_with_origin(
        root,
        name,
        delivery_toml_name="delivery.toml",
        delivery_pin_line=f"Preset: stackos.sdlc.delivery v{delivery_version} (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )


def _configure(home: Path, *repos: Path, gate: bool = True) -> None:
    lines = ["repos:"]
    for repo in repos:
        lines += [f"  {repo.name}:", f'    path: "{repo}"']
        if gate:
            lines.append(f'    gateCommand: ["{sys.executable}", "-c", "pass"]')
    config = home / ".config" / "stackos" / "repos.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _extend(settings: Settings, project_id: int, **values: Any) -> None:
    engine = create_engine(f"sqlite:///{settings.db_path}")
    with Session(engine) as session:
        session.add(
            WorkflowTemplateExtension(
                project_id=project_id,
                workflow_key="engineering.bounded-slice",
                **values,
            )
        )
        session.commit()
    engine.dispose()


def _park(repo: Path, issue_id: str, **values: Any) -> Path:
    logs = repo / ".stackos" / "runs" / issue_id
    logs.mkdir(parents=True)
    parked = {"issue_id": issue_id, "status": "needs_owner", "parked_at": _PARKED_AT, **values}
    (logs / "parked.json").write_text(json.dumps(parked), encoding="utf-8")
    return logs


def _forbid_deliver(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("no delivery expected")


# --- Tracker policy and account ------------------------------------------------------------


def test_policy_uses_extension_defaults_and_explicit_overrides(
    tmp_path: Path, settings: Settings
) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    _extend(
        settings,
        17,
        input_defaults_json={
            "working_state": "Doing",
            "owner_label": "owner-hold",
            "owner_principal_refs": ["provider-object:lead"],
        },
    )
    policy = load_tracker_policy(17, settings=settings)
    assert (policy.working_state, policy.review_state) == ("Doing", "In Review")
    assert (policy.owner_label, policy.queue_label) == ("owner-hold", "stackos")
    assert policy.owner_principal_refs == ("provider-object:lead",)

    tracker = connect_tracker(
        17, settings=settings, call=FakeTrackerDaemon(), owner_label="hold", queue_label=""
    )
    assert (tracker.policy.owner_label, tracker.policy.queue_label) == ("hold", None)
    assert tracker.policy.queue_state == "Todo"


@pytest.mark.parametrize(
    "defaults",
    [{"owner_label": " "}, {"queue_state": 3}, {"owner_principal_refs": ["Someone"]}],
)
def test_invalid_project_policy_fails_closed(
    tmp_path: Path, settings: Settings, defaults: dict[str, Any]
) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    _extend(settings, 17, input_defaults_json=defaults)
    with pytest.raises(TrackerError, match="TRACKER_POLICY_INVALID"):
        load_tracker_policy(17, settings=settings)


def test_other_tracker_provider_stops_before_any_call_or_worktree(
    tmp_path: Path, settings: Settings
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    contracts = [
        {"key": key, "provider": "jira", "action": f"jira.{key}"}
        for key in ("search", "issue", "states", "labels", "comments", "move", "escalate")
    ] + [{"key": "comment", "provider": "jira", "action": "jira.comment"}]
    _extend(settings, 17, template_overrides_json={"action_contracts": contracts})
    daemon = FakeTrackerDaemon()
    with pytest.raises(TrackerError, match=r"UNSUPPORTED_TRACKER_PROVIDER.*startDelivery"):
        deliver_issue("PROJ-101", settings=settings, operation_call=daemon, home=tmp_path)
    assert daemon.calls == []
    assert not (repo / ".worktrees").exists()


def test_unreachable_daemon_has_its_own_error(tmp_path: Path, settings: Settings) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    with pytest.raises(TrackerError, match="DAEMON_UNAVAILABLE"):
        connect_tracker(17, settings=settings)

    def _refuse(_name: str, _arguments: dict[str, Any]) -> Any:
        raise DaemonAPIError(None, "is StackOS running?")

    with pytest.raises(TrackerError, match="DAEMON_UNAVAILABLE"):
        connect_tracker(17, settings=settings, call=_refuse)


# --- Reads -----------------------------------------------------------------------------------


def test_partial_lists_are_never_used(tmp_path: Path, settings: Settings) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    daemon = FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web"))
    pages = 0

    def _endless(name: str, arguments: dict[str, Any]) -> Any:
        nonlocal pages
        result = daemon(name, arguments)
        if arguments.get("action_ref") == "linear.comments.list":
            pages += 1
            result["data"]["output_json"]["data"]["comments"]["pageInfo"] = {
                "hasNextPage": True,
                "endCursor": f"cursor-{pages}",
            }
        return result

    tracker = connect_tracker(17, settings=settings, call=_endless)
    with pytest.raises(TrackerError, match="TRACKER_PAGINATION_LIMIT"):
        tracker.fetch_issue("PROJ-101")
    assert pages == 40


def test_full_label_page_counts_as_a_possible_owner_hold(
    tmp_path: Path, settings: Settings
) -> None:
    labels = ("stackos", *(f"label-{n}" for n in range(49)))
    crowded = issue_doc("PROJ-1", repo="acme-web", labels=labels)
    held = issue_doc("PROJ-2", repo="acme-web", labels=("stackos", "Needs-Owner"))
    ready = issue_doc("PROJ-3", repo="acme-web", labels=labels[:49])
    assert owner_hold_cleared(crowded, "needs-owner") is False
    assert owner_hold_cleared({"labels": None}, "needs-owner") is False

    bind_project(settings, _repo(tmp_path, "acme-web"))
    tracker = connect_tracker(17, settings=settings, call=FakeTrackerDaemon(crowded, held, ready))
    assert [x["identifier"] for x in tracker.queue_candidates()] == ["PROJ-3"]


def test_connected_account_is_an_owner_only_when_listed(tmp_path: Path, settings: Settings) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    own_issue = issue_doc("PROJ-101", repo="acme-web", assignee=BOT_REF)
    tracker = connect_tracker(17, settings=settings, call=FakeTrackerDaemon())
    assert tracker.authorized_owner_refs(own_issue) == set()
    assert tracker.authorized_owner_refs(issue_doc("PROJ-102", repo="acme-web")) == {OWNER_REF}

    _extend(settings, 17, input_defaults_json={"owner_principal_refs": [BOT_REF]})
    tracker = connect_tracker(17, settings=settings, call=FakeTrackerDaemon())
    assert tracker.authorized_owner_refs(own_issue) == {BOT_REF}


@pytest.mark.parametrize("assignee", [BOT_REF, None])
def test_parked_issue_that_nobody_may_answer_is_reported(
    tmp_path: Path, settings: Settings, assignee: str | None
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _park(repo, "PROJ-101")
    reply = comment("reply", "Go.", _REPLY_AT, BOT_REF)
    issue = issue_doc(
        "PROJ-101", repo="acme-web", assignee=assignee, comments=[reply], labels=("needs-owner",)
    )
    tick = watch_once(
        settings=settings,
        operation_call=FakeTrackerDaemon(issue),
        deliver_fn=_forbid_deliver,
        home=tmp_path,
    )
    (parked,) = tick["parked_needs_attention"]
    assert parked["issue_id"] == "PROJ-101"
    assert "owner_principal_refs" in parked["reason"]
    assert BOT_REF in parked["reason"]


def test_own_comments_never_answer_for_a_listed_account(tmp_path: Path, settings: Settings) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _extend(settings, 17, input_defaults_json={"owner_principal_refs": [BOT_REF]})
    issue = issue_doc("PROJ-101", repo="acme-web", assignee=BOT_REF)
    daemon = FakeTrackerDaemon(issue)

    def _pass(_c: Any, _wt: Path, _mode: Any, ctx: dict[str, Any]) -> list[Any]:
        verdict = {
            "verdict": "PASS",
            "tree": ctx["candidate_tree_sha"],
            "evidence": "Verified.",
            "findings": [],
        }
        return [("reviewer", lambda _a: RawReviewerInvocation(structured_output=verdict))]

    def _build(_c: Any, worktree: Path, _prompt: dict[str, Any]) -> dict[str, Any]:
        (worktree / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        return {"status": "ready", "summary": "Done"}

    kwargs: dict[str, Any] = {
        "settings": settings,
        "operation_call": daemon,
        "publish_fn": lambda *_a, **_k: "https://github.com/acme/web/pull/1",
        "fetch_remote": False,
        "home": tmp_path,
    }
    deliver_issue("PROJ-101", builder_fn=_build, reviewer_factory=_pass, **kwargs)
    blocked = {"status": "blocked", "summary": "Question"}
    deliver_issue("PROJ-101", builder_fn=lambda *_a: blocked, **kwargs)
    issue["labels"] = {"nodes": []}
    # Both headless comments stay newer than the park time, as a slow local clock would show.
    parked_file = repo / ".stackos" / "runs" / "PROJ-101" / "parked.json"
    parked = json.loads(parked_file.read_text(encoding="utf-8"))
    parked |= {"parked_at": "2020-01-01T00:00:00+00:00", "bot_comment_id": None}
    parked_file.write_text(json.dumps(parked), encoding="utf-8")
    assert len(issue["comments"]["nodes"]) == 2
    tick = watch_once(
        settings=settings, operation_call=daemon, deliver_fn=_forbid_deliver, home=tmp_path
    )
    assert (tick["action"], tick["parked_needs_attention"]) == ("idle", [])


# --- Lease races -----------------------------------------------------------------------------


def test_watch_stays_alive_when_a_daemon_delivery_owns_the_project(
    tmp_path: Path, settings: Settings
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    engine = create_engine(f"sqlite:///{settings.db_path}")
    with Session(engine) as session:
        tracker = TaskTracker(project_id=17, key="default", name="Tracker", config_json={})
        session.add(tracker)
        session.flush()
        assert tracker.id is not None
        session.add(
            TrackerTask(
                project_id=17,
                tracker_id=tracker.id,
                key="T-1",
                title="Daemon delivery",
                status=TrackerItemStatus.IN_PROGRESS,
                source_kind=TrackerSourceKind.MANUAL,
                metadata_json={"delivery": {"status": "running", "project_dir": str(repo)}},
            )
        )
        session.commit()
    engine.dispose()
    kwargs: dict[str, Any] = {
        "settings": settings,
        "operation_call": FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web")),
        "home": tmp_path,
    }

    def _deliver(issue_id: str, **kw: Any) -> Any:
        return deliver_issue(issue_id, **kw, publish_fn=lambda *_a, **_k: "unused")

    with pytest.raises(SliceLeaseConflictError, match="Daemon task_delivery"):
        _deliver("PROJ-101", **kwargs)
    tick = watch_once(**kwargs, deliver_fn=_deliver)
    assert (tick["action"], tick["issue_id"]) == ("busy", "PROJ-101")
    assert "Daemon task_delivery" in tick["reason"]

    def _corrupt(*_a: Any, **_k: Any) -> Any:
        raise SliceLeaseCorruptError("unreadable")

    with pytest.raises(SliceLeaseCorruptError):
        watch_once(**kwargs, deliver_fn=_corrupt)


# --- Proof gate revision ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("configured", "override", "scripts", "expected"),
    [
        (False, None, {"test": "true", "verify": "true"}, "npm run verify"),
        (False, ("custom",), {"test": "true", "verify": "true"}, "custom"),
        (True, None, {"test": "true", "verify": "true"}, f"{sys.executable} -c pass"),
        (False, None, {}, None),
        (False, ("custom",), {}, "custom"),
    ],
)
def test_derived_gate_follows_the_fetched_base(
    tmp_path: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    configured: bool,
    override: tuple[str, ...] | None,
    scripts: dict[str, str],
    expected: str | None,
) -> None:
    repo = _repo(tmp_path, "acme-web")

    def _commit_scripts(root: Path, value: dict[str, str]) -> None:
        (root / "package.json").write_text(json.dumps({"scripts": value}), encoding="utf-8")
        _git(root, "add", "package.json")
        _git(root, "commit", "-m", "scripts")
        _git(root, "push", "origin", "main")

    _commit_scripts(repo, {"test": "true"})
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(tmp_path / "acme-web-origin.git"), str(other))
    _commit_scripts(other, scripts)
    _configure(tmp_path, repo, gate=configured)
    bind_project(settings, repo)
    gates: list[str] = []

    def _gate(_wt: Path, _logs: Path, command: Any, **_kwargs: Any) -> Any:
        gates.append(" ".join(command))
        raise RuntimeError("stop after the gate")

    monkeypatch.setattr("stackos.headless.runner.run_deterministic_gate", _gate)
    daemon = FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web"))
    built: list[bool] = []

    def _build(*_a: Any) -> dict[str, Any]:
        built.append(True)
        return {"status": "ready", "summary": "Done"}

    with pytest.raises(RuntimeError, match="stop after the gate" if expected else "gateCommand"):
        deliver_issue(
            "PROJ-101",
            settings=settings,
            operation_call=daemon,
            gate_command_override=override,
            builder_fn=_build,
            publish_fn=lambda *_a, **_k: "unused",
            home=tmp_path,
        )
    assert gates == ([expected] if expected else [])
    if expected is None:
        assert built == []
        assert [args for _, args in daemon.calls if args.get("confirm_direct")] == []


# --- Read cost -------------------------------------------------------------------------------


def test_reads_are_small_and_stored_only_when_too_large(tmp_path: Path, settings: Settings) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))
    failure: dict[str, Any] = {}

    def _fail(action: str, arguments: dict[str, Any]) -> None:
        transient = arguments["output_policy_json"]["mode"] == "transient"
        if action == "linear.comments.list" and transient and failure:
            raise DaemonAPIError(409, {"detail": "failed", "data": failure})

    issue = issue_doc("PROJ-101", repo="acme-web")
    daemon = FakeTrackerDaemon(issue, before=_fail)
    tracker = connect_tracker(17, settings=settings, call=daemon)

    def _modes(action: str) -> list[str]:
        return [x["output_policy_json"]["mode"] for x in daemon.requests(action)]

    tracker.fetch_issue("PROJ-101")
    tracker.queue_candidates()
    reads = [args for name, args in daemon.calls if name != "toolProfile.resolve"]
    assert {x["output_policy_json"]["mode"] for x in reads} == {"transient"}
    assert all("idempotency_key" not in x for x in reads)
    assert max(x["input_json"].get("first", 0) for x in reads) == 25

    daemon.calls.clear()
    failure |= {"output_bytes": 300_000, "max_inline_bytes": 262_144}
    tracker.fetch_issue("PROJ-101")
    assert _modes("linear.comments.list") == ["transient", "inline"]

    daemon.calls.clear()
    failure |= {"output_bytes": 10}
    with pytest.raises(TrackerError, match="TRACKER_READ_FAILED"):
        tracker.fetch_issue("PROJ-101")
    assert _modes("linear.comments.list") == ["transient"]

    tracker.post_comment(issue, "Hi", attempt="lease-1")
    assert _modes("linear.comments.create") == ["inline"]


# --- Writes ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "data", "code"),
    [
        (422, {}, "TRACKER_WRITE_REJECTED"),
        (409, {"provider_error": {"outcome_unknown": False}}, "TRACKER_WRITE_REJECTED"),
        (409, {"provider_executed": False}, "TRACKER_WRITE_REJECTED"),
        (409, {"provider_error": {"outcome_unknown": True}}, "TRACKER_WRITE_OUTCOME_UNKNOWN"),
        (409, {"retry_safe": False}, "TRACKER_WRITE_OUTCOME_UNKNOWN"),
        (409, {}, "TRACKER_WRITE_OUTCOME_UNKNOWN"),
        (500, {}, "TRACKER_WRITE_OUTCOME_UNKNOWN"),
        (None, {}, "TRACKER_WRITE_OUTCOME_UNKNOWN"),
    ],
)
def test_failed_write_is_sent_once_and_classified(
    tmp_path: Path, settings: Settings, status: int | None, data: dict[str, Any], code: str
) -> None:
    bind_project(settings, _repo(tmp_path, "acme-web"))

    def _fail(action: str, _arguments: dict[str, Any]) -> None:
        if action == "linear.comments.create":
            raise DaemonAPIError(status, {"detail": "failed", "data": data})

    daemon = FakeTrackerDaemon(before=_fail)
    tracker = connect_tracker(17, settings=settings, call=daemon)
    with pytest.raises(TrackerError) as caught:
        tracker.post_comment(issue_doc("PROJ-101", repo="acme-web"), "Hi", attempt="lease-1")
    assert caught.value.code == code
    (request,) = daemon.requests("linear.comments.create")
    assert request["confirm_direct"] is True
    assert request["intent_summary"] and request["idempotency_key"]


# --- Several projects ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("routed", "project_id", "state"),
    [("acme-web", 17, "In Progress"), ("acme-api", 18, "In Review")],
)
def test_issue_lookup_needs_one_account_and_writes_use_the_routed_project(
    tmp_path: Path, settings: Settings, routed: str, project_id: int, state: str
) -> None:
    web, api = _repo(tmp_path, "acme-web"), _repo(tmp_path, "acme-api")
    _configure(tmp_path, web, api)
    bind_project(settings, web)
    bind_project(settings, api, project_id=18, name="acme-api")
    _extend(settings, 18, input_defaults_json={"working_state": "In Review"})
    issue = issue_doc("PROJ-101", repo=routed)
    daemon = FakeTrackerDaemon(issue)
    kwargs: dict[str, Any] = {
        "settings": settings,
        "operation_call": daemon,
        "home": tmp_path,
        "fetch_remote": False,
        "publish_fn": lambda *_a, **_k: "unused",
        "builder_fn": lambda *_a: {"status": "blocked", "summary": "Question"},
    }
    daemon.credential_by_project = {17: "credential:one", 18: "credential:two"}
    with pytest.raises(TrackerError, match=r"PROJECT_REQUIRED.*--project"):
        deliver_issue("PROJ-101", **kwargs)
    assert daemon.requests("linear.issues.search") == []

    daemon.credential_by_project = {}
    assert deliver_issue("PROJ-101", **kwargs).status == "escalated_needs_owner"
    writes = [args for _, args in daemon.calls if args.get("confirm_direct")]
    assert len(writes) == 3
    assert {args["project_id"] for args in writes} == {project_id}
    assert issue["state"]["name"] == state


def test_watch_skips_only_the_project_that_cannot_run(tmp_path: Path, settings: Settings) -> None:
    web, api = _repo(tmp_path, "acme-web"), _repo(tmp_path, "acme-api")
    _configure(tmp_path, web, api)
    bind_project(settings, web)
    daemon = FakeTrackerDaemon()
    tick = watch_once(settings=settings, operation_call=daemon, home=tmp_path)
    assert tick["action"] == "idle"
    assert [x["code"] for x in tick["skipped_projects"]] == ["PROJECT_NOT_LINKED"]
    with pytest.raises(TrackerError, match="PROJECT_NOT_LINKED"):
        watch_once(
            project_selector="acme-api", settings=settings, operation_call=daemon, home=tmp_path
        )


# --- Saved owner replies ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "cursor",
    [
        {
            "issue_id": "PROJ-101",
            "consumed_comment_ids": ["raw-linear-uuid"],
            "active_claim": None,
            "claims": {"raw-linear-uuid": {"comment_id": "raw-linear-uuid"}},
        },
        {
            "issue_id": "PROJ-101",
            "consumed_comment_ids": [],
            "active_claim": {"issue_id": "PROJ-101", "comment_id": "raw-linear-uuid"},
            "claims": {},
        },
        {"consumed_comment_ids": "?"},
        "not an object",
    ],
)
def test_old_or_broken_reply_state_never_resumes(
    tmp_path: Path, settings: Settings, cursor: Any
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    logs = _park(repo, "PROJ-101", bot_comment_id="raw-bot-uuid")
    state = logs / "consumed-owner-replies.json"
    state.write_text(json.dumps(cursor), encoding="utf-8")
    before = state.read_bytes()
    reply = comment("reply", "Go.", _REPLY_AT)
    issue = issue_doc("PROJ-101", repo="acme-web", comments=[reply], labels=())
    tick = watch_once(
        settings=settings,
        operation_call=FakeTrackerDaemon(issue),
        deliver_fn=_forbid_deliver,
        home=tmp_path,
    )
    assert tick["action"] == "idle"
    assert [x["issue_id"] for x in tick["parked_needs_attention"]] == ["PROJ-101"]
    with pytest.raises(SliceLeaseConflictError):
        _claim_owner_reply(
            logs,
            issue_id="PROJ-101",
            comment_id=reply["comment_ref"],
            authorized_owner_id=OWNER_REF,
            reply_body="Go.",
            reply_created_at=_REPLY_AT,
            lease_id="lease-2",
            holder_owns_slice_lease=True,
        )
    assert state.read_bytes() == before


# --- Publisher -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("git@github.com:acme/web.git", "github.com"),
        ("ssh://git@github.com:22/acme/web.git", "github.com"),
        ("https://user:pw@GitHub.com/acme/web.git", "github.com"),
        ("git@github.com.evil.test:acme/web.git", "github.com.evil.test"),
        ("https://github.com@evil.test/acme/web.git", "evil.test"),
        ("https://evil.test/github.com/web.git", "evil.test"),
        ("git@gitlab.com:github.com/web.git", "gitlab.com"),
        ("http://github.com/acme/web.git", None),
        ("https://evil.test\\@github.com/acme/web.git", None),
        ("ext::sh -c github.com", None),
        ("/srv/github.com:web.git", None),
        ("", None),
    ],
)
def test_remote_host(url: str, host: str | None) -> None:
    assert remote_host(url) == host


def test_unsupported_vcs_stops_before_worktree_and_tracker_writes(
    tmp_path: Path, settings: Settings
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _git(repo, "remote", "set-url", "origin", "git@github.com.evil.test:acme/web.git")
    daemon = FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web"))
    with pytest.raises(RuntimeError, match=r"UNSUPPORTED_VCS_PROVIDER.*github\.com\.evil\.test"):
        deliver_issue("PROJ-101", settings=settings, operation_call=daemon, home=tmp_path)
    assert not (repo / ".worktrees").exists()
    assert [args for _, args in daemon.calls if args.get("confirm_direct")] == []


def test_every_push_target_must_be_github(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    monkeypatch.setattr("stackos.headless.vcs.shutil.which", lambda _name: "/opt/bin/gh")
    _git(repo, "remote", "set-url", "origin", "git@github.com:acme/web.git")
    _, contracts = load_repo_contracts(settings=settings, home=tmp_path)
    assert require_github_publisher(contracts["acme-web"]) == "/opt/bin/gh"
    _git(repo, "remote", "set-url", "--push", "origin", "https://gitlab.com/acme/web.git")
    with pytest.raises(RuntimeError, match=r"UNSUPPORTED_VCS_PROVIDER.*gitlab\.com"):
        require_github_publisher(contracts["acme-web"])


# --- Protected role files --------------------------------------------------------------------


def test_declared_role_files_only_add_protection(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "acme-web")
    (repo / "roles").mkdir()
    (repo / "roles" / "builder.md").write_text("role\n", encoding="utf-8")
    (repo / "roles" / "link.md").symlink_to("../src/linked-role.md")
    (repo / "src" / "linked-role.md").write_text("role\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "roles")
    base = _git(repo, "rev-parse", "HEAD")
    worktree = repo / ".worktrees" / "PROJ-101"
    _git(repo, "worktree", "add", "-b", "stackos/PROJ-101", str(worktree), base)

    declared = resolve_declared_paths(
        worktree,
        (
            str(repo / "roles" / "x" / ".." / "builder.md"),
            "roles/link.md",
            "../outside.md",
            "/etc/hosts",
            ".",
        ),
        repo_root=repo,
    )
    assert declared == ("roles/builder.md", "roles/link.md", "src/linked-role.md")
    baseline = snapshot_protected_control_state(worktree, declared)

    def _violations(rel: str, declared_paths: tuple[str, ...]) -> tuple[str, ...]:
        path = worktree / rel
        original = path.read_bytes() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("changed\n", encoding="utf-8")
        result = check_write_scope(
            worktree,
            base,
            allowed_write_globs=("**",),
            allow_protected_writes=True,
            baseline_control_snapshot=baseline if declared_paths else None,
            declared_paths=declared_paths,
        )
        if original is None:
            path.unlink()
        else:
            path.write_bytes(original)
        return tuple(result.protected_violations)

    assert "roles/builder.md" in _violations("roles/builder.md", declared)
    assert "src/linked-role.md" in _violations("src/linked-role.md", declared)
    assert "roles/builder.md" in _violations("roles/builder.md", ("ROLES/Builder.md",))
    assert _violations("src/app.py", declared) == ()
    assert ".codex/agents/delivery.toml" in _violations(".codex/agents/delivery.toml", ())


def test_delivery_protects_the_role_file_that_the_project_declares(
    tmp_path: Path, settings: Settings
) -> None:
    repo = _repo(tmp_path, "acme-web")
    (repo / "src" / "builder-role.md").write_text("role\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "role")
    _git(repo, "push", "origin", "main")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    agents = {"delivery_agent": {"source_ref": {"source_path": "src/builder-role.md"}}}
    engine = create_engine(f"sqlite:///{settings.db_path}")
    with Session(engine) as session:
        session.add(
            TaskTracker(
                project_id=17,
                key="default",
                name="Tracker",
                config_json={"delivery": {"agents": agents}},
            )
        )
        session.commit()
    engine.dispose()

    def _edit_role(_c: Any, worktree: Path, _prompt: dict[str, Any]) -> dict[str, Any]:
        (worktree / "src" / "builder-role.md").write_text("weaker\n", encoding="utf-8")
        return {"status": "ready", "summary": "Done"}

    outcome = deliver_issue(
        "PROJ-101",
        settings=settings,
        operation_call=FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web")),
        allowed_globs_override=("**",),
        builder_fn=_edit_role,
        publish_fn=lambda *_a, **_k: "unused",
        fetch_remote=False,
        home=tmp_path,
    )
    assert outcome.status == "escalated_needs_owner"
    assert "src/builder-role.md" in outcome.reason


# --- Preflight -------------------------------------------------------------------------------


def _refuse_all_calls(_name: str, _arguments: dict[str, Any]) -> Any:
    raise AssertionError("offline preflight must not call the daemon")


def test_drifted_repo_does_not_block_a_healthy_selection(
    tmp_path: Path, settings: Settings
) -> None:
    healthy = _repo(tmp_path, "acme-web")
    drifted = _repo(tmp_path, "acme-api", delivery_version="0.0.1")
    _configure(tmp_path, healthy, drifted)
    offline: dict[str, Any] = {
        "settings": settings,
        "skip_network": True,
        "operation_call": _refuse_all_calls,
        "home": tmp_path,
    }
    both = run_preflight(**offline)
    assert both.ok is False
    assert both.local_runtime["ok"] is True
    assert {x["name"]: x["status"] for x in both.delivery_base} == {
        "acme-web": "READY",
        "acme-api": "ACTION_REQUIRED",
    }
    one = run_preflight(project_selector="acme-web", **offline)
    assert one.ok is True
    # Uncommitted role edits do not change the readiness of the source revision.
    (healthy / ".codex" / "agents" / "delivery.toml").write_text("dirty\n", encoding="utf-8")
    dirty = run_preflight(project_selector="acme-web", **offline)
    assert dirty.ok is True
    assert dirty.delivery_base[0]["root_checkout_dirty"] is True


def test_preflight_needs_a_gate_command(tmp_path: Path, settings: Settings) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo, gate=False)
    report = run_preflight(settings=settings, skip_network=True, home=tmp_path)
    assert report.ok is False
    assert report.local_runtime["ok"] is True
    assert report.delivery_base[0]["status"] == "ACTION_REQUIRED"
    assert "gateCommand" in report.delivery_base[0]["error"]


def test_online_preflight_reports_each_blocked_part(tmp_path: Path, settings: Settings) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)

    def _no_account(name: str, _arguments: dict[str, Any]) -> Any:
        assert name == "toolProfile.resolve"
        return {"data": {"ready": False, "warnings": ["no linear Account is attached"]}}

    report = run_preflight(settings=settings, operation_call=_no_account, home=tmp_path)
    assert report.ok is False
    (tracker,) = report.local_runtime["tracker"]["projects"]
    assert tracker["code"] == "TRACKER_ACCOUNT_NOT_CONNECTED"
    (vcs,) = report.local_runtime["vcs"]["repositories"]
    assert "UNSUPPORTED_VCS_PROVIDER" in vcs["error"]
    assert report.delivery_base[0]["status"] == "READY"


def test_cli_preflight_without_repos_yaml(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("STACKOS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(settings.state_dir))
    monkeypatch.chdir(tmp_path)
    run: Callable[..., Any] = CliRunner().invoke
    offline = run(app, ["headless", "preflight", "--offline"])
    assert offline.exit_code == 0, offline.output
    assert "repos.yaml: not configured" in offline.output
    assert offline.output.count("skipped_offline") == 3
    assert run(app, ["headless", "preflight"]).exit_code == 1
    assert run(app, ["headless", "preflight", "--offline", "-p", "acme-web"]).exit_code == 1
    monkeypatch.setenv("STACKOS_REPOS_FILE", str(tmp_path / "missing.yaml"))
    assert run(app, ["headless", "preflight", "--offline"]).exit_code == 1


def test_missing_gate_names_the_setting(tmp_path: Path, settings: Settings) -> None:
    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo, gate=False)
    bind_project(settings, repo)
    daemon: OperationCall = FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web"))
    with pytest.raises(RuntimeError, match="gateCommand"):
        deliver_issue(
            "PROJ-101",
            settings=settings,
            operation_call=daemon,
            publish_fn=lambda *_a, **_k: "unused",
            home=tmp_path,
        )
    assert not (repo / ".worktrees").exists()
    assert os.environ.get("LINEAR_API_KEY") is None


# --- Native role, host, and model configurability --------------------------------------------


def _seed_tracker_delivery(
    settings: Settings, project_id: int, delivery_payload: dict[str, Any]
) -> None:
    engine = create_engine(f"sqlite:///{settings.db_path}")
    with Session(engine) as session:
        existing = session.get(TaskTracker, project_id)
        if existing is not None:
            session.delete(existing)
            session.flush()
        session.add(
            TaskTracker(
                id=project_id,
                project_id=project_id,
                key="default",
                name="Tracker",
                config_json={"delivery": delivery_payload},
            )
        )
        session.commit()
    engine.dispose()


def test_non_default_hosts_custom_models_and_stage_envelope_dispatch_natively(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.headless.jail import compute_worktree_tree_sha
    from stackos.host_mcp.result import AgentRunResult

    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _seed_tracker_delivery(
        settings,
        17,
        {
            "host_key": "grok",
            "agents": {
                "delivery_agent": {
                    "name": "custom_builder",
                    "instructions": "Implement bounded slice per repo contract.",
                    "host_key": "grok",
                    "model": "grok-custom-builder-v9",
                },
                "review_agent": {
                    "name": "custom_reviewer",
                    "instructions": "Audit candidate tree independently.",
                    "host_key": "claude-code",
                    "model": "claude-opus-5-6",
                    "model_reasoning_effort": "high",
                },
            },
        },
    )

    dispatched: list[dict[str, Any]] = []

    def _fake_run_agent(
        host_key: str,
        project_dir: Path,
        instructions: str,
        prompt: str,
        output_schema: dict[str, Any],
        **kwargs: Any,
    ) -> AgentRunResult:
        parsed_prompt = json.loads(prompt)
        dispatched.append(
            {
                "host_key": host_key,
                "project_dir": Path(project_dir),
                "instructions": instructions,
                "prompt": parsed_prompt,
                "schema": output_schema,
                "kwargs": kwargs,
            }
        )
        if "status" in output_schema.get("properties", {}):
            (Path(project_dir) / "src" / "app.py").write_text("VALUE = 77\n", encoding="utf-8")
            return AgentRunResult(
                exit_code=0,
                result={
                    "status": "ready",
                    "summary": "Updated VALUE to 77.",
                    "blocker_question": None,
                    "recommendation": None,
                },
            )
        tree = compute_worktree_tree_sha(Path(project_dir))
        return AgentRunResult(
            exit_code=0,
            result={
                "verdict": "PASS",
                "tree": tree,
                "evidence": "Verified custom host/model review.",
                "findings": [],
            },
        )

    monkeypatch.setattr("stackos.host_mcp.run_agent", _fake_run_agent)
    sample_pr = f"{_HTTPS_PREFIX}{_GH_HOST}/acme/web/pull/101"
    daemon = FakeTrackerDaemon(issue_doc("PROJ-101", repo="acme-web"))
    outcome = deliver_issue(
        "PROJ-101",
        settings=settings,
        operation_call=daemon,
        publish_fn=lambda *_a, **_k: sample_pr,
        fetch_remote=False,
        home=tmp_path,
    )
    assert outcome.status == "published_draft_pr"
    assert len(dispatched) == 2

    builder_call, reviewer_call = dispatched
    assert builder_call["host_key"] == "grok"
    assert builder_call["kwargs"]["model"] == "grok-custom-builder-v9"
    assert builder_call["kwargs"]["sandbox"] == "workspace-write"
    assert "Implement bounded slice per repo contract." in builder_call["instructions"]
    assert "build_iter_0 -> gate_iter_0 -> review_iter_0" in builder_call["instructions"]
    assert "status='ready'" in builder_call["instructions"]
    assert builder_call["prompt"]["stage"] == "build_iter_0"
    assert (
        builder_call["prompt"]["stage_envelope"]["pipeline"]
        == "build_iter_0 -> gate_iter_0 -> review_iter_0"
    )

    assert reviewer_call["host_key"] == "claude-code"
    assert reviewer_call["kwargs"]["model"] == "claude-opus-5-6"
    assert reviewer_call["kwargs"]["model_reasoning_effort"] == "high"
    assert reviewer_call["kwargs"]["sandbox"] == "workspace-write"
    assert reviewer_call["instructions"] == "Audit candidate tree independently."
    assert reviewer_call["prompt"]["reviewer_id"] == "review_agent"


def test_codex_source_ref_and_configured_triad_roster_dispatch_natively(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.headless.jail import compute_worktree_tree_sha
    from stackos.host_mcp.result import AgentRunResult

    repo = _repo(tmp_path, "acme-web")
    (repo / ".codex" / "agents" / "custom-builder.toml").write_text(
        'name = "custom_builder"\n'
        'description = "Custom Codex builder role"\n'
        'model_reasoning_effort = "high"\n'
        'developer_instructions = """\n'
        "Preset: stackos.sdlc.delivery v0.7.35 (required)\n"
        "Follow custom TOML builder instructions.\n"
        '"""\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".codex/agents/custom-builder.toml")
    _git(repo, "commit", "-m", "add custom codex builder role")
    _git(repo, "push", "origin", "main")

    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _seed_tracker_delivery(
        settings,
        17,
        {
            "agents": {
                "delivery_agent": {
                    "host_key": "codex",
                    "provider": "custom-gateway",
                    "model": "custom-codex-model-v4",
                    "source_ref": {
                        "host_key": "codex",
                        "native_name": "custom_builder",
                        "source_path": ".codex/agents/custom-builder.toml",
                    },
                },
                "review_agent": {
                    "name": "primary_reviewer",
                    "instructions": "Primary reviewer prompt.",
                    "host_key": "grok",
                    "model": "grok-reviewer-alpha",
                },
                "secondary_reviewer": {
                    "name": "secondary_reviewer",
                    "instructions": "Secondary reviewer prompt.",
                    "host_key": "claude-code",
                    "model": "claude-sonnet-5-6",
                    "model_reasoning_effort": "medium",
                },
                "tertiary_reviewer": {
                    "name": "tertiary_reviewer",
                    "instructions": "Tertiary reviewer prompt.",
                    "host_key": "grok",
                    "model": "grok-reviewer-gamma",
                },
            }
        },
    )

    dispatched: list[tuple[str, str | None, str | None]] = []

    def _fake_run_agent(
        host_key: str,
        project_dir: Path,
        instructions: str,
        prompt: str,
        output_schema: dict[str, Any],
        **kwargs: Any,
    ) -> AgentRunResult:
        parsed = json.loads(prompt)
        dispatched.append((host_key, kwargs.get("model"), parsed.get("reviewer_id")))
        if "status" in output_schema.get("properties", {}):
            assert "Follow custom TOML builder instructions." in instructions
            assert kwargs.get("provider") == "custom-gateway"
            assert "model_reasoning_effort" not in kwargs
            assert kwargs.get("native_settings") == {"model_reasoning_effort": "high"}
            (Path(project_dir) / "src" / "app.py").write_text("VALUE = 88\n", encoding="utf-8")
            return AgentRunResult(
                exit_code=0,
                result={
                    "status": "ready",
                    "summary": "Built via codex source_ref.",
                    "blocker_question": None,
                    "recommendation": None,
                },
            )
        if parsed.get("reviewer_id") == "tertiary_reviewer":
            return AgentRunResult(
                exit_code=1,
                result=None,
                raw_text=None,
                error="reviewer transport timeout",
            )
        tree = compute_worktree_tree_sha(Path(project_dir))
        return AgentRunResult(
            exit_code=0,
            result={
                "verdict": "PASS",
                "tree": tree,
                "evidence": f"Approved by {parsed.get('reviewer_id')}.",
                "findings": [],
            },
        )

    monkeypatch.setattr("stackos.host_mcp.run_agent", _fake_run_agent)
    sample_pr = f"{_HTTPS_PREFIX}{_GH_HOST}/acme/web/pull/102"
    daemon = FakeTrackerDaemon(issue_doc("PROJ-102", repo="acme-web"))
    outcome = deliver_issue(
        "PROJ-102",
        reviewer_mode="triad",
        settings=settings,
        operation_call=daemon,
        publish_fn=lambda *_a, **_k: sample_pr,
        fetch_remote=False,
        home=tmp_path,
    )
    assert outcome.status == "published_draft_pr"
    assert outcome.degraded_quorum is True
    assert dispatched == [
        ("codex", "custom-codex-model-v4", None),
        ("grok", "grok-reviewer-alpha", "review_agent"),
        ("claude-code", "claude-sonnet-5-6", "secondary_reviewer"),
        ("grok", "grok-reviewer-gamma", "tertiary_reviewer"),
        ("grok", "grok-reviewer-gamma", "tertiary_reviewer"),
    ]


def test_single_reviewer_arbitrary_host_model_parks_on_missing_structured_output(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.host_mcp.result import AgentRunResult

    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _seed_tracker_delivery(
        settings,
        17,
        {
            "agents": {
                "delivery_agent": {
                    "name": "custom_builder",
                    "instructions": "Implement slice.",
                    "host_key": "claude-code",
                    "model": "claude-sonnet-5-6",
                },
                "review_agent": {
                    "name": "custom_single_reviewer",
                    "instructions": "Independent single reviewer.",
                    "host_key": "grok",
                    "model": "custom-arbitrary-reviewer-v2",
                },
            }
        },
    )

    reviewer_attempts = 0

    def _fake_run_agent(
        _host_key: str,
        project_dir: Path,
        _instructions: str,
        _prompt: str,
        output_schema: dict[str, Any],
        **_kwargs: Any,
    ) -> AgentRunResult:
        nonlocal reviewer_attempts
        if "status" in output_schema.get("properties", {}):
            (Path(project_dir) / "src" / "app.py").write_text("VALUE = 55\n", encoding="utf-8")
            return AgentRunResult(
                exit_code=0,
                result={
                    "status": "ready",
                    "summary": "Built slice.",
                    "blocker_question": None,
                    "recommendation": None,
                },
            )
        reviewer_attempts += 1
        return AgentRunResult(
            exit_code=0,
            result=None,
            raw_text="Unstructured prose without JSON verdict.",
            error="missing native structured_output",
        )

    monkeypatch.setattr("stackos.host_mcp.run_agent", _fake_run_agent)
    daemon = FakeTrackerDaemon(issue_doc("PROJ-103", repo="acme-web"))
    outcome = deliver_issue(
        "PROJ-103",
        reviewer_mode="single",
        settings=settings,
        operation_call=daemon,
        publish_fn=lambda *_a, **_k: "unused",
        fetch_remote=False,
        home=tmp_path,
    )
    assert outcome.status == "review_transport_blocked"
    assert reviewer_attempts == 2
    parked = json.loads(
        (repo / ".stackos" / "runs" / "PROJ-103" / "parked.json").read_text(encoding="utf-8")
    )
    assert parked["status"] == "review_transport_blocked"
    assert "review_agent" in parked["reason"]


def test_preflight_fails_closed_on_missing_roles_and_probes_only_referenced_hosts(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import stackos.host_mcp.service as hmcp_service

    repo = _repo(tmp_path, "acme-web")
    _configure(tmp_path, repo)
    bind_project(settings, repo)
    _git(repo, "remote", "set-url", "origin", f"git@{_GH_HOST}:acme/web.git")
    monkeypatch.setattr("stackos.headless.vcs.shutil.which", lambda _name: "/opt/bin/gh")
    monkeypatch.setattr("stackos.headless.runner.github_auth_error", lambda _bin: None)
    daemon = FakeTrackerDaemon()

    # 1. Unconfigured TaskTracker delivery bindings fail closed in preflight and deliver_issue.
    unconfigured = run_preflight(settings=settings, operation_call=daemon, home=tmp_path)
    assert unconfigured.ok is False
    assert unconfigured.local_runtime["agent_hosts"]["ok"] is False
    (proj_probe,) = unconfigured.local_runtime["agent_hosts"]["projects"]
    assert proj_probe["ok"] is False
    assert "no configured delivery_agent / review_agent" in proj_probe["error"]

    with pytest.raises(ValueError, match="no configured delivery_agent / review_agent"):
        deliver_issue(
            "PROJ-104",
            settings=settings,
            operation_call=FakeTrackerDaemon(issue_doc("PROJ-104", repo="acme-web")),
            publish_fn=lambda *_a, **_k: "unused",
            fetch_remote=False,
            home=tmp_path,
        )

    # 2. Half-configured project (delivery_agent only, missing review_agent) fails closed.
    _seed_tracker_delivery(
        settings,
        17,
        {
            "agents": {
                "delivery_agent": {
                    "name": "only_builder",
                    "instructions": "Build only.",
                    "host_key": "grok",
                    "model": "grok-builder-1",
                }
            }
        },
    )
    missing_review = run_preflight(settings=settings, operation_call=daemon, home=tmp_path)
    assert missing_review.ok is False
    assert (
        "no configured 'review_agent'"
        in missing_review.local_runtime["agent_hosts"]["projects"][0]["error"]
    )

    # 3. Role-scoped host probing checks ONLY the hosts referenced by delivery_agent/review_agent.
    _seed_tracker_delivery(
        settings,
        17,
        {
            "agents": {
                "delivery_agent": {
                    "name": "grok_builder",
                    "instructions": "Build slice.",
                    "host_key": "grok",
                    "model": "grok-builder-1",
                },
                "review_agent": {
                    "name": "claude_reviewer",
                    "instructions": "Review slice.",
                    "host_key": "claude-code",
                    "model": "claude-sonnet-5-6",
                },
            }
        },
    )
    probed_hosts: list[str] = []
    real_def_by_key = hmcp_service._definition_by_key
    available_bins = {"grok": "/opt/bin/grok"}

    def _spy_definition(host_key: str) -> Any:
        probed_hosts.append(host_key)
        real_def = real_def_by_key(host_key)
        if real_def is None:
            return None
        from dataclasses import replace as dc_replace

        return dc_replace(real_def, cli=lambda _home, hk=host_key: available_bins.get(hk))

    monkeypatch.setattr(hmcp_service, "_definition_by_key", _spy_definition)

    missing_claude = run_preflight(settings=settings, operation_call=daemon, home=tmp_path)
    assert missing_claude.ok is False
    assert [h["host_key"] for h in missing_claude.local_runtime["agent_hosts"]["hosts"]] == [
        "grok",
        "claude-code",
    ]
    assert "codex" not in probed_hosts
    assert "antigravity" not in probed_hosts

    available_bins["claude-code"] = "/opt/bin/claude"
    probed_hosts.clear()
    ready = run_preflight(settings=settings, operation_call=daemon, home=tmp_path)
    assert ready.ok is True
    assert [h["host_key"] for h in ready.local_runtime["agent_hosts"]["hosts"]] == [
        "grok",
        "claude-code",
    ]
    assert "codex" not in probed_hosts
    assert "antigravity" not in probed_hosts

    # 4. Triad mode fails closed when fewer than 3 reviewer roles are configured.
    triad_missing = run_preflight(
        reviewer_mode="triad", settings=settings, operation_call=daemon, home=tmp_path
    )
    assert triad_missing.ok is False
    assert (
        "Triad review requires 3 configured reviewer roles"
        in triad_missing.local_runtime["agent_hosts"]["projects"][0]["error"]
    )
