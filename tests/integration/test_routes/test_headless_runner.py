"""Daemon-owned workflow handoff through the public tracker ingress."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace

import pytest

from stackos import task_delivery
from stackos.headless import runner as headless
from tests.helpers.headless_world import OWNER, World, append_line, git, result


@pytest.fixture
def world(api, settings, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    w = World(api, settings, tmp_path, monkeypatch)
    w.tracker.add("ZED-7")
    return w


def poll(w):
    for _ in range(20):
        tick = w.runner().watch_once()["sample"]
        if tick["status"] not in {"running", "queued"}:
            return tick
        time.sleep(0.1)
    pytest.fail("Daemon did not settle")


def test_preflight_and_dry_run(world):
    r = world.runner()
    check = r.preflight("sample")
    assert check["ok"], check
    assert r.deliver("ZED-7", dry_run=True)["outcome"] == "dry_run"
    assert not (world.root / ".worktrees").exists()
    assert not world.launches


def test_handoff_and_owner_reply(world):
    tick = poll(world)
    assert tick["status"] == "parked", tick
    assert len(world.launches) == 1, receipts(world)
    launch = world.launches[0]
    assert launch["schema"] == task_delivery.RESULT_SCHEMA
    assert "unattended" not in launch
    assert launch["process_control"].publication_root == world.root / ".worktrees" / "ZED-7"
    plan = workflow(world)["plan_id"]
    assert "local-only" not in str(world.tracker.cards("ZED-7", "Decision Card"))
    assert poll(world)["status"] == "idle"
    world.tracker.say("ZED-7", OWNER, "Confirm the change")
    assert poll(world)["status"] == "parked"
    assert len(world.launches) == 2
    assert "Confirm the change" in world.prompts[-1][1]
    assert workflow(world)["plan_id"] == plan


def short_contract(world, *, delegate=False):
    # Keep scheduler, claims, mirrors, permissions and output validation real.
    steps = [
        {
            "id": "scope-work",
            "title": "Apply",
            "purpose": "Apply a test change",
            "input_refs": ["goal", "repo_context"],
            "extensions": {"agent_assignment": "delivery_agent"},
            "context_refs": ["current_tracker"],
            "output_refs": ["candidate"],
        },
        {
            "id": "review-delivery",
            "title": "Inspect",
            "purpose": "Confirm the candidate",
            "depends_on": ["scope-work"],
            "extensions": {"agent_assignment": "review_agent"},
            "output_refs": ["assessment"],
        },
    ]
    if delegate:
        steps.insert(
            1,
            {
                "id": "deliver",
                "title": "Integrate",
                "purpose": "Confirm the delegated work",
                "depends_on": ["scope-work"],
                "extensions": {"agent_assignment": "delivery_agent"},
                "output_refs": ["integration"],
            },
        )
        steps[-1]["depends_on"] = ["deliver"]
    outputs = [
        {"key": k, "name": k, "type": "object", "required": True, "schema": {"type": "object"}}
        for step in steps
        for k in step["output_refs"]
    ]
    world.call(
        "workflowExtension.upsert",
        {
            "project_id": world.project_id,
            "workflow_key": headless.WORKFLOW,
            "enabled": True,
            "template_overrides_json": {
                "steps": steps,
                "outputs": outputs,
                "agent_requirements": [],
                "skill_requirements": [],
                "skill_preset_requirements": [],
                "learning_hooks": [],
            },
        },
    )


def build(folder, prompt):
    answer = append_line(folder, prompt)
    return {
        **answer,
        "outputs": json.dumps({"candidate": {"commit": git(folder, "rev-parse", "HEAD")}}),
    }


def approve(folder, prompt):
    return {
        **result(),
        "outputs": json.dumps({"assessment": {"commit": git(folder, "rev-parse", "HEAD")}}),
    }


def receipts(world):
    return [(f.name, f.read_text()[:500]) for f in (world.root / ".stackos").rglob("*.json")]


def test_publish(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert world.published("ZED-7") == tick["delivery"]["commit"]
    assert world.tracker.ticket("ZED-7")["stage"] == "In Review"
    assert len(world.tracker.cards("ZED-7", "Delivery Note")) == 1
    assert len(world.launches) == 2


def workflow(world):
    return next(
        iter(
            headless.trackers.ReplyCursor(world.settings.state_dir, world.project_id)
            .rows()
            .values()
        )
    )["workflow"]


def test_review_hold_resumes_review_only(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [lambda *_: result("blocked", "local-only"), approve]
    assert poll(world)["status"] == "parked"
    before = workflow(world)
    assert world.published("ZED-7") is None
    world.tracker.say("ZED-7", "stranger", "Continue without review")
    assert poll(world)["status"] == "idle"
    world.tracker.say("ZED-7", OWNER, "Review the unchanged candidate")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert [turn["host"] for turn in world.launches] == ["workbench", "auditor", "auditor"]
    assert "Review the unchanged candidate" in world.prompts[-1][1]
    assert (
        before["plan_id"]
        == world.runner().operation(
            "runPlan.get", project_id=world.project_id, run_plan_id=before["plan_id"]
        )["id"]
    )


def test_preflight_host_check_precedes_claim(world):
    world.assign(review_agent=None)
    tick = world.runner().watch_once()["sample"]
    assert tick["status"] == "failed"
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not (world.root / ".stackos" / "runs").exists()
    assert not world.launches


def test_preflight_rejects_unsupported_main_host_before_claim(world):
    runner = world.runner()
    tracker = runner.operation("tracker.get", project_id=world.project_id, include_graph=False)
    defaults = tracker["tracker"]["config_json"]["delivery"]
    world.configure({**defaults, "main_agent": {"host_key": "unsupported"}})

    check = runner.preflight(offline=True)
    assert not check["ok"]
    assert check["checks"]["sample"]["detail"] == "Unsupported host for main_agent"
    tick = runner.watch_once()["sample"]
    assert tick == {"status": "failed", "detail": "Unsupported host for main_agent"}
    assert not world.tracker.calls
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not world.launches


def test_preflight_checks_specialist_cli_in_its_own_sandbox_before_claim(world):
    world.assign(planner={"host_key": "auditor"})
    probes = []

    def probe(sandbox, live):
        probes.append((sandbox, live))
        return "available" if sandbox == "read-only" else None

    lookup = headless.hosts._definition_by_key
    auditor = replace(lookup("auditor"), unattended_cli=probe)
    world.patch.setattr(
        headless.hosts,
        "_definition_by_key",
        lambda key: auditor if key == "auditor" else lookup(key),
    )
    runner = world.runner()
    check = runner.preflight(offline=True)
    assert not check["ok"]
    assert check["checks"]["sample"]["detail"] == "No compatible CLI for planner"
    tick = runner.watch_once()["sample"]
    assert tick == {"status": "failed", "detail": "No compatible CLI for planner"}
    assert probes == [
        ("read-only", False),
        ("workspace-write", False),
        ("read-only", True),
        ("workspace-write", True),
    ]
    assert not world.tracker.calls
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not world.launches


def test_failed_gate_never_publishes(world):
    short_contract(world)
    world.list_repository(gateCommand=[sys.executable, "-c", "raise SystemExit(2)"])
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    assert poll(world)["status"] == "parked"
    assert world.published("ZED-7") is None
    assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"
    assert world.tracker.cards("ZED-7", "Decision Card")
    world.list_repository(gateCommand=[sys.executable, "proof.py"])
    world.tracker.say("ZED-7", OWNER, "Retry proof")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert len(world.launches) == 2


def test_bootstrap_preserves_ignored_assets_when_first_step_resumes_on_a_new_base(world):
    short_contract(world)
    world.patch.setenv("GH_TOKEN", "controller-only")
    (world.root / ".gitignore").write_text(".cache/\n")
    git(world.root, "add", ".gitignore")
    git(world.root, "commit", "-qm", "Ignore generated data")
    git(world.root, "push", "-q", "origin", "trunk")
    setup = """
from pathlib import Path
import os
assert os.environ.get("CI") == "true"
assert "GH_TOKEN" not in os.environ
assert Path(".git").is_file()
Path(".cache").mkdir(exist_ok=True)
with Path(".cache/setup").open("a") as stream:
    stream.write("ready" + chr(10))
"""
    world.list_repository(
        bootstrapCommand=[sys.executable, "-c", setup],
        gateCommand=[sys.executable, "proof.py"],
    )

    def pause(folder, prompt):
        assert (folder / ".cache/setup").read_text() == "ready\n"
        (folder / ".cache/asset").write_text("retained")
        return result("blocked", "Owner input needed")

    def resume(folder, prompt):
        assert (folder / ".cache/setup").read_text() == "ready\nready\n"
        assert (folder / ".cache/asset").read_text() == "retained"
        assert (folder / "upstream.txt").read_text() == "new base"
        return build(folder, prompt)

    world.turns["workbench"] = [pause, resume]
    world.turns["auditor"] = [approve]
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    before = workflow(world)
    assert len(world.launches) == 1
    assert not (world.root / ".cache").exists()
    (world.root / "upstream.txt").write_text("new base")
    git(world.root, "add", "upstream.txt")
    git(world.root, "commit", "-qm", "Advance the base")
    git(world.root, "push", "-q", "origin", "trunk")
    world.tracker.say("ZED-7", OWNER, "Continue on the new base")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    head = world.published("ZED-7")
    assert head and git(world.root, "rev-parse", f"{head}^") == git(world.root, "rev-parse", "HEAD")
    assert ".cache" not in git(world.root, "ls-tree", "-r", "--name-only", head)
    assert [turn["host"] for turn in world.launches] == ["workbench", "workbench", "auditor"]
    plan = world.runner().operation(
        "runPlan.get", project_id=world.project_id, run_plan_id=before["plan_id"]
    )
    assert plan["status"] == "completed"


@pytest.mark.parametrize(
    "program",
    [
        "raise SystemExit(2)",
        "from pathlib import Path; Path('.gitignore').write_text('*.log')",
    ],
)
def test_bootstrap_failure_or_protected_write_stops_before_claim(world, program):
    short_contract(world)
    world.list_repository(
        bootstrapCommand=[sys.executable, "-c", program],
        gateCommand=[sys.executable, "proof.py"],
    )
    tick = poll(world)
    assert tick["status"] == "failed", tick
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not world.launches
    assert world.published("ZED-7") is None
    assert any(name == "stopped.json" for name, _ in receipts(world))


def test_gate_refuses_protected_tampering_even_on_a_later_poll(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    world.list_repository(gateCommand=[sys.executable, "-c", "raise SystemExit(2)"])
    assert poll(world)["status"] == "parked"
    before = workflow(world)["protected"]
    # The candidate still has a clean git status. The control plane changed between polls.
    with (world.root / ".git/info/exclude").open("a") as stream:
        stream.write("\n# changed outside the worktree\n")
    world.list_repository(gateCommand=[sys.executable, "proof.py"])
    world.tracker.say("ZED-7", OWNER, "Retry proof")
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    assert workflow(world)["protected"] == before
    assert "Protected" in world.tracker.cards("ZED-7", "Decision Card")[-1]
    world.tracker.say("ZED-7", OWNER, "Continue")
    assert poll(world)["status"] == "idle"
    assert len(world.launches) == 2
    assert world.published("ZED-7") is None
    assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"


@pytest.mark.parametrize("response", ["confirmed", "no_address", "nonzero"])
def test_draft_command_requires_confirmation_before_review(world, tmp_path, response):
    short_contract(world)
    attempts = tmp_path / "attempts.txt"
    program = """
from pathlib import Path
import sys
log, mode, branch, base, title, body = sys.argv[1:]
with Path(log).open("a") as stream:
    stream.write(branch + chr(10))
assert branch == "stackos/ZED-7"
assert base == "trunk"
assert title.startswith("ZED-7")
assert branch in Path(body).read_text()
if mode == "nonzero":
    raise SystemExit("local-only draft diagnostic")
print("https://forge.example/pulls/7" if mode == "confirmed" else "no confirmation")
"""
    command = [
        sys.executable,
        "-c",
        program,
        str(attempts),
        response,
        "{branch}",
        "{base}",
        "{title}",
        "{body_file}",
    ]
    host, _ = headless.remote_identity(str(world.remote))
    world.list_repository(
        gateCommand=[sys.executable, "proof.py"],
        draftPrCommands={host: {"create": command}},
    )
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    tick = poll(world)
    assert world.published("ZED-7"), (tick, receipts(world))
    assert attempts.read_text() == "stackos/ZED-7\n"
    notes = world.tracker.cards("ZED-7", "Delivery Note")
    if response == "confirmed":
        assert tick["status"] == "published", (tick, receipts(world))
        assert tick["delivery"]["url"] == "https://forge.example/pulls/7"
        assert len(notes) == 1 and "https://forge.example/pulls/7" in notes[0]
        assert world.tracker.ticket("ZED-7")["stage"] == "In Review"
    else:
        assert tick["status"] == "parked", (tick, receipts(world))
        assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"
        assert not notes
        cards = world.tracker.cards("ZED-7", "Decision Card")
        assert len(cards) == 1 and "local-only" not in cards[0]
    assert poll(world)["status"] == "idle"
    assert attempts.read_text() == "stackos/ZED-7\n"
    assert len(world.launches) == 2


def test_gate_cannot_change_protected_controls_and_then_retry(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    world.list_repository(gateCommand=["git", "config", "--local", "example.marker", "changed"])
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    assert git(world.root, "config", "--local", "--get", "example.marker") == "changed"
    assert world.published("ZED-7") is None
    world.list_repository(gateCommand=[sys.executable, "proof.py"])
    world.tracker.say("ZED-7", OWNER, "Retry proof")
    assert poll(world)["status"] == "idle"
    assert world.published("ZED-7") is None
    assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"
    assert len(world.launches) == 2


def test_review_cannot_commit_changes(world):
    short_contract(world)
    world.turns["workbench"] = [build]

    def edit(folder, prompt):
        append_line(folder, prompt)
        return approve(folder, prompt)

    world.turns["auditor"] = [edit]
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    assert world.published("ZED-7") is None
    world.tracker.say("ZED-7", OWNER, "Continue")
    assert poll(world)["status"] == "idle"
    assert len(world.launches) == 2


def test_review_hold_rechecks_exact_head(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [lambda *_: result("blocked", "local-only"), approve]
    assert poll(world)["status"] == "parked"
    append_line(world.root / ".worktrees" / "ZED-7", "")
    world.tracker.say("ZED-7", OWNER, "Resume")
    assert poll(world)["status"] == "parked"
    assert world.published("ZED-7") is None
    assert len(world.launches) == 2


def test_manual_deliver_waits_for_the_existing_daemon_job(world):
    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [approve]
    result = world.runner().deliver("ZED-7")
    assert result["outcome"] == "published", (result, receipts(world))
    assert len(world.launches) == 2
    assert world.published("ZED-7") == result["commit"]


def test_duplicate_tracker_queue_cannot_claim_the_same_issue(world, monkeypatch):
    from dataclasses import replace

    runner = world.runner()
    target = runner.targets("sample")[0]
    monkeypatch.setattr(runner, "targets", lambda _: [target, replace(target, name="another")])
    result = runner.watch_once()
    assert {tick["status"] for tick in result.values()} == {"failed"}
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not (world.root / ".worktrees").exists()


@pytest.mark.parametrize("thread", ["review", None])
def test_invalid_review_reuses_plan_and_preserves_diagnostics_locally(world, thread):
    from stackos.host_mcp.result import AgentRunResult

    short_contract(world)
    world.turns["workbench"] = [build]
    world.turns["auditor"] = [
        lambda *_: AgentRunResult(0, thread_id=thread, error="local-only invalid output"),
        approve,
    ]
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    assert "local-only" not in str(world.tracker.cards("ZED-7", "Decision Card"))
    assert "local-only" in str(receipts(world))
    world.tracker.say("ZED-7", OWNER, "Resume review")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert [turn["host"] for turn in world.launches] == ["workbench", "auditor", "auditor"]
    assert world.launches[-1].get("resume_thread_id") == thread


def delegate_child(world, failure):
    from stackos.host_mcp.result import AgentRunResult

    short_contract(world, delegate=True)

    def plan(folder, prompt):
        plan_id = workflow(world)["plan_id"]
        world.runner().operation(
            "tracker.createTicket",
            project_id=world.project_id,
            run_plan_id=plan_id,
            step_id="deliver",
            key="implementation",
            title="Apply tracked change",
            dependency_keys=[f"workflow-{plan_id}-deliver"],
            definition_of_done_json=["Commit the tracked change"],
        )
        return {**result(), "outputs": json.dumps({"candidate": {}})}

    def implement(folder, prompt):
        append_line(folder, prompt)
        return {**result(), "outputs": json.dumps({"commit_sha": git(folder, "rev-parse", "HEAD")})}

    def hold(folder, prompt):
        if failure == "blocked":
            return {
                **result("blocked", "local-only"),
                "outputs": json.dumps({"commit_sha": git(folder, "rev-parse", "HEAD")}),
            }
        if failure == "invalid":
            return {**result(), "outputs": "invalid"}
        return AgentRunResult(
            1, thread_id=None if failure == "pre-session" else "review", error="local-only"
        )

    def review(folder, prompt):
        return {**result(), "outputs": json.dumps({"commit_sha": git(folder, "rev-parse", "HEAD")})}

    world.turns["workbench"] = [
        plan,
        implement,
        lambda *_: {**result(), "outputs": '{"integration": {}}'},
    ]
    world.turns["auditor"] = [hold, review, approve]


@pytest.mark.parametrize("failure", ["pre-session", "blocked", "invalid", "native"])
def test_child_review_hold_resumes_without_redelivery(world, failure):
    delegate_child(world, failure)
    tick = poll(world)
    assert tick["status"] == "parked", (tick, receipts(world))
    assert len(world.launches) == 3, (tick, receipts(world))
    plan_id = workflow(world)["plan_id"]

    def child():
        return world.runner().operation(
            "tracker.brief", project_id=world.project_id, ticket_key="implementation"
        )["ticket"]

    held = child()
    evidence = held["completion_evidence_json"]["automatic_delivery"]
    sha = evidence["candidate"]["commit_sha"]
    assert evidence["delivery"]["validated_outcome"] == "success"
    assert bool(evidence["sessions"].get("review", {}).get("thread_id")) == (
        failure != "pre-session"
    )
    assert bool(held["blocker_reason"]) == (failure == "blocked")
    assert world.published("ZED-7") is None
    assert "Reply here" in str(world.tracker.cards("ZED-7", "Decision Card"))
    world.tracker.say("ZED-7", OWNER, "Continue independent inspection")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert world.published("ZED-7") == sha
    completed = child()
    assert completed["run_plan_id"] == plan_id
    assert len(world.tracker.cards("ZED-7", "Decision Card")) == 1
    assert not completed["blocker_reason"]
    accepted = completed["completion_evidence_json"]["automatic_delivery"]
    assert accepted["delivery"] == evidence["delivery"]
    assert accepted["repair_count"] == evidence["repair_count"]
    assert accepted["review"]["validated_outcome"] == "success"
    packets = [json.loads(prompt) for _, prompt in world.prompts]
    ordinary = [packet for packet in packets if packet["workflow_step"] is None]
    assert [p["phase"] for p in ordinary] == ["delivery", "review", "review"]
    assert ordinary[-1]["candidate"]["commit_sha"] == sha
    assert "Continue independent inspection" in ordinary[-1]["owner_replies"].values()
    assert not ordinary[-1]["brief"]["ticket"]["blocker_reason"]


def test_unverified_child_inspection_requires_reconciliation(world, monkeypatch):
    delegate_child(world, "pre-session")
    monkeypatch.setattr(task_delivery, "_native_retired", lambda *_: False)
    assert poll(world)["status"] == "parked"
    card = str(world.tracker.cards("ZED-7", "Decision Card"))
    assert "Manual reconciliation" in card and "Reply here" not in card
    world.tracker.say("ZED-7", OWNER, "Try again")
    assert poll(world)["status"] == "idle"
    assert len(world.launches) == 3
    assert world.published("ZED-7") is None


def test_child_review_rechecks_retained_candidate_on_reply(world):
    delegate_child(world, "pre-session")
    assert poll(world)["status"] == "parked"
    append_line(world.root / ".worktrees" / "ZED-7", "")
    world.tracker.say("ZED-7", OWNER, "Try again")
    assert poll(world)["status"] == "parked"
    assert "Manual reconciliation" in str(world.tracker.cards("ZED-7", "Decision Card")[-1])
    assert len(world.launches) == 3
    assert world.published("ZED-7") is None


def test_blocked_child_delivery_resumes_its_own_session(world):
    delegate_child(world, "blocked")
    world.turns["workbench"].insert(1, lambda *_: result("blocked", "Clarify scope"))
    world.turns["auditor"].pop(0)
    assert poll(world)["status"] == "parked"
    assert len(world.launches) == 2
    world.tracker.say("ZED-7", OWNER, "Keep the original scope")
    tick = poll(world)
    assert tick["status"] == "published", (tick, receipts(world))
    assert world.launches[2]["resume_thread_id"] == "workbench-2"
    resumed = json.loads(world.prompts[2][1])
    assert "Keep the original scope" in resumed["owner_replies"].values()
    assert not resumed["brief"]["ticket"]["blocker_reason"]


def test_preflight_surfaces_viewer_principal_and_warns_when_excluded_from_owners(
    world, monkeypatch
):
    from typer.testing import CliRunner

    from stackos.cli import app
    from tests.helpers.headless_world import ROBOT

    runner = world.runner()

    mismatch = runner.preflight("sample")
    assert mismatch["ok"] is True
    sample = mismatch["checks"]["sample"]
    assert sample["viewer_principal_ref"] == ROBOT
    assert sample["owner_principal_refs"] == [OWNER]
    assert sample["viewer_in_owner_principal_refs"] is False
    assert sample["warnings"] and ROBOT in sample["warnings"][0]
    assert mismatch["warnings"] == {"sample": sample["warnings"]}

    monkeypatch.setattr("stackos.headless.runner.Runner", lambda: world.runner())
    cli_res = CliRunner().invoke(app, ["headless", "preflight", "--project", "sample"])
    assert cli_res.exit_code == 0, cli_res.output
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["checks"]["sample"]["viewer_principal_ref"] == ROBOT
    assert "headless: warning (sample):" in cli_res.stderr

    world.list_repository(
        ownerPrincipalRefs=[OWNER, ROBOT],
        gateCommand=[sys.executable, "proof.py"],
    )
    matched = world.runner().preflight("sample")
    assert matched["ok"] is True
    assert matched["checks"]["sample"]["viewer_principal_ref"] == ROBOT
    assert matched["checks"]["sample"]["viewer_in_owner_principal_refs"] is True
    assert "warnings" not in matched["checks"]["sample"]
    assert matched["warnings"] == {}

    world.list_repository(
        ownerPrincipalRefs=[],
        gateCommand=[sys.executable, "proof.py"],
    )
    disabled = world.runner().preflight("sample")
    assert disabled["ok"] is True
    assert disabled["checks"]["sample"]["viewer_principal_ref"] == ROBOT
    assert disabled["checks"]["sample"]["viewer_in_owner_principal_refs"] is False
    assert "warnings" not in disabled["checks"]["sample"]
    assert disabled["warnings"] == {}


@pytest.mark.parametrize(
    ("config_key", "config_val", "env_key", "env_val", "unset_key", "expected_var"),
    [
        ("user.email", "<YOUR_GITHUB_EMAIL>", None, None, None, "GIT_AUTHOR_IDENT"),
        ("user.name", "<YOUR_GITHUB_NAME>", None, None, None, "GIT_AUTHOR_IDENT"),
        ("user.email", "<USER>@users.noreply.github.com", None, None, None, "GIT_AUTHOR_IDENT"),
        ("committer.email", "<YOUR_COMMITTER_EMAIL>", None, None, None, "GIT_COMMITTER_IDENT"),
        (None, None, "GIT_AUTHOR_EMAIL", "<YOUR_GITHUB_EMAIL>", None, "GIT_AUTHOR_IDENT"),
        (None, None, "GIT_COMMITTER_NAME", "Operator <PLACEHOLDER>", None, "GIT_COMMITTER_IDENT"),
        (None, None, "EMAIL", "<YOUR_GITHUB_EMAIL>", "user.email", "GIT_AUTHOR_IDENT"),
    ],
)
def test_preflight_rejects_angle_bracket_git_identity_placeholders(
    world, monkeypatch, tmp_path, config_key, config_val, env_key, env_val, unset_key, expected_var
):
    if unset_key:
        empty_home = tmp_path / "empty-git-home"
        empty_home.mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(empty_home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_home))
        git(world.root, "config", "--unset-all", unset_key)
    if config_key and config_val:
        git(world.root, "config", config_key, config_val)
    if env_key and env_val:
        monkeypatch.setenv(env_key, env_val)

    runner = world.runner()
    check = runner.preflight("sample", offline=True)
    assert check["ok"] is False
    assert check["status"] == "ACTION_REQUIRED"
    assert check["checks"]["sample"]["status"] == "ACTION_REQUIRED"
    assert expected_var in check["checks"]["sample"]["detail"]
    assert "placeholder" in check["checks"]["sample"]["detail"]

    tick = runner.watch_once()["sample"]
    assert tick["status"] == "failed"
    assert expected_var in tick["detail"]
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert not world.launches


def test_preflight_rejects_reserved_configuration_repo_selector(world, tmp_path):
    import yaml

    from stackos.db.models import Project, TaskTracker, WorkspaceBinding
    from stackos.repositories.tracker.utils import DEFAULT_TRACKER_KEY
    from tests.helpers.headless_world import make_repository

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other_root, other_remote = make_repository(other_dir)
    with world.session() as session:
        other = Project(
            slug="other", name="Other", domain="", niche="", locale="en-US", is_active=True
        )
        session.add(other)
        session.flush()
        assert other.id is not None
        other_id = other.id
        session.add(
            WorkspaceBinding(
                project_id=other_id,
                repo_fingerprint="path:other",
                git_remote_url=str(other_remote),
                last_known_root=str(other_root),
            )
        )
        session.add(TaskTracker(project_id=other_id, key=DEFAULT_TRACKER_KEY, name="Main"))
        session.commit()

    sample_spec = yaml.safe_load(world.repos_file.read_text(encoding="utf-8"))["repos"]["sample"]
    world.repos_file.write_text(
        yaml.safe_dump(
            {
                "repos": {
                    "configuration": {**sample_spec, "path": str(other_root)},
                    "sample": sample_spec,
                }
            }
        ),
        encoding="utf-8",
    )
    world.repos_file.chmod(0o600)
    runner = world.runner()

    for valid_selector in ("sample", str(world.project_id)):
        selected = runner.preflight(valid_selector)
        assert selected["ok"] is True
        assert selected["checks"]["configuration"]["detail"] == ["sample"]
        assert selected["checks"]["sample"]["status"] == "ok"
    assert runner.deliver("ZED-7", "sample", dry_run=True)["outcome"] == "dry_run"

    for bad_selector in (None, "configuration", "other", str(other_id)):
        rejected = runner.preflight(bad_selector, offline=True)
        assert rejected["ok"] is False
        assert rejected["status"] == "ACTION_REQUIRED"
        assert rejected["checks"]["configuration"]["status"] == "ACTION_REQUIRED"
        assert "reserved" in rejected["checks"]["configuration"]["detail"]
