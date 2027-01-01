"""The unattended runner end to end, on the real app, schema, Git and process groups."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import select
from typer.testing import CliRunner

from stackos.agents.loader import AgentPresetLoader
from stackos.cli import app as cli
from stackos.config import Settings
from stackos.db.models import (
    AgentRequest,
    AgentRequestAttentionStatus,
    AgentRequestStatus,
    Project,
    ProjectSetupReceipt,
    TaskTracker,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
    WorkspaceBinding,
)
from stackos.headless import runner as headless
from stackos.headless.jail import common_dir
from stackos.headless.lease import (
    SliceLease,
    SliceLeaseConflictError,
    SliceLeaseCorruptError,
    SliceLeaseError,
)
from stackos.host_mcp import service as hosts
from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.project_setup_schema import _digest
from tests.helpers.headless_world import (
    OWNER,
    ROBOT,
    STRANGER,
    World,
    append_line,
    approve,
    git,
)


@pytest.fixture
def world(
    api: TestClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> World:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    return World(api, settings, tmp_path, monkeypatch)


def _blocked(question: str) -> Callable[[Path, str], dict[str, Any]]:
    return lambda _dir, _prompt: {"status": "blocked", "summary": "Stopped.", "question": question}


def _write(name: str, content: str) -> Callable[[Path, str], dict[str, Any]]:
    def turn(project_dir: Path, _prompt: str) -> dict[str, Any]:
        (project_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (project_dir / name).write_text(content, encoding="utf-8")
        return {"status": "ready", "summary": "Wrote a file.", "question": ""}

    return turn


def _untouched(world: World) -> bool:
    return not (world.root / ".worktrees").exists() and not (world.root / ".stackos").exists()


def _failures(report: dict[str, Any]) -> dict[str, str]:
    (project,) = report["projects"].values()
    rows = {**project["delivery_base"], **project["external"]}
    return {k: str(v["detail"]) for k, v in rows.items() if v["status"] == "ACTION_REQUIRED"}


# ---- configuration comes only from the project --------------------------------


def test_other_tracker_remote_hosts_and_models_deliver_without_code_changes(world: World) -> None:
    world.tracker.add("ZED-7")
    ready = world.runner().preflight("sample")
    assert ready["ok"], json.dumps(ready, indent=2, default=str)

    result = world.runner().deliver("ZED-7", "sample")

    assert result["outcome"] == "published", result
    commit = result["commit"]
    assert world.published("ZED-7") == commit
    assert git(world.root, "show", f"{commit}:app.txt") == "one\ntwo"
    assert git(world.root, "rev-parse", f"{commit}^") == git(world.root, "rev-parse", "trunk")
    assert git(world.root, "status", "--porcelain") == ""

    built, reviewed = world.launches
    assert built["unattended"] is reviewed["unattended"] is True
    assert (built["host"], built["model"], built["sandbox"]) == (
        *("workbench", "wb-large-7"),
        "workspace-write",
    )
    assert (reviewed["host"], reviewed["model"], reviewed["sandbox"]) == (
        *("auditor", "aud-fine-2"),
        "read-only",
    )
    assert world.tracker.ticket("ZED-7")["stage"] == "In Review"
    (note,) = world.tracker.cards("ZED-7", "Delivery Note")
    assert commit in note and "proof.py" in note

    records = [p for p in (world.root / ".stackos").rglob("*.json")]
    assert {p.stem for p in records} >= {"build_iter_1", "gate_iter_1", "published"}
    private = [*records, *(world.settings.state_dir / "headless").iterdir()]
    assert {stat.S_IMODE(p.stat().st_mode) for p in private} == {0o600}


def test_builder_prompt_hands_off_to_the_outer_gate_and_review(world: World) -> None:
    world.tracker.add("ZED-7")
    world.runner().deliver("ZED-7", "sample")

    host, prompt = world.prompts[0]
    assert host == "workbench"
    assert "build_iter_1 -> gate_iter_1 -> review_iter_1" in prompt
    assert 'Returning status "ready" is the handoff' in prompt
    assert '"blocked" because independent review' in " ".join(prompt.split())
    assert "review_agent" in prompt


def test_a_role_gets_its_preset_because_it_cannot_ask_stackos_for_it(world: World) -> None:
    world.tracker.add("ZED-7")
    world.runner().deliver("ZED-7", "sample")
    built, reviewed = world.launches
    preset = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery", repo_root=".").preset
    assert built["instructions"].startswith("Build it.")
    assert preset.prompt_contract.mission in built["instructions"]
    assert all(
        rule in json.loads(built["instructions"].splitlines()[-1])["must_not_do"]
        for rule in preset.prompt_contract.must_not_do
    )
    assert "StackOS tools are switched off" in built["instructions"]
    assert reviewed["instructions"] == "Judge it.", "it names no preset"
    assert "StackOS tools are missing" in " ".join(world.prompts[0][1].split())


def test_an_app_that_keeps_its_connections_is_refused_before_anything_starts(world: World) -> None:
    known = hosts._definitions
    world.patch.setattr(
        hosts, "_definitions", lambda: tuple(replace(item, unattended=False) for item in known())
    )
    report = world.runner().preflight("sample", offline=True)
    assert "without its MCP servers" in _failures(report)["roles"]


def test_offline_preflight_fails_closed_without_a_configured_project(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.helpers.prepared_app import prepare_app_database

    monkeypatch.setenv("STACKOS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(settings.state_dir))
    monkeypatch.setenv("STACKOS_REPOS_FILE", str(tmp_path / "absent.yaml"))

    missing = CliRunner().invoke(cli, ["headless", "preflight", "--offline"])
    assert missing.exit_code == 1
    assert json.loads(missing.stdout)["status"] == "ACTION_REQUIRED"
    assert not settings.db_path.exists()

    prepare_app_database(settings)
    empty = CliRunner().invoke(cli, ["headless", "preflight", "--offline"])
    assert empty.exit_code == 1
    report = json.loads(empty.stdout)
    assert (report["ok"], report["projects"]) == (False, {})
    assert report["local_runtime"]["configuration"]["status"] == "ok"
    assert report["local_runtime"]["projects"]["status"] == "ACTION_REQUIRED"


def test_offline_preflight_checks_everything_local_and_contacts_nothing(world: World) -> None:
    git(world.root, "remote", "set-url", "origin", str(world.remote))
    world.remote.rename(world.remote.with_name("offline.git"))

    report = world.runner().preflight("sample", offline=True)

    assert report["ok"], report
    external = report["projects"]["sample"]["external"]
    assert {row["status"] for row in external.values()} == {"skipped_offline"}
    assert any("ticketry" in name for name in external)
    assert world.tracker.calls == []
    assert (
        "does not appear to be a git repository"
        in _failures(world.runner().preflight("sample"))["repository"]
    )


def _pinned(pin: str, named: str = "Source preset:") -> Callable[[World], None]:
    role = {"name": "b", "host_key": "workbench", "model": "wb-large-7"}
    text = f"Build.\n{named} stackos.sdlc.delivery {pin}"
    return lambda world: world.assign(delivery_agent={**role, "instructions": text})


def _role(key: str, **fields: Any) -> Callable[[World], None]:
    role = {"name": "r", "instructions": "Work.", **fields}
    return lambda world: world.assign(**{key: role})


def _change_project(world: World, **facts: Any) -> None:
    with world.session() as session:
        project = session.get(Project, world.project_id)
        assert project is not None
        for name, value in facts.items():
            setattr(project, name, value)
        session.add(project)
        session.commit()


@pytest.mark.parametrize(
    ("change", "check", "problem"),
    [
        (lambda w: w.configure({}), "roles", "for delivery_agent"),
        (lambda w: w.configure({"gateCommand": ["true"]}), "roles", "gateCommand"),
        (lambda w: w.assign(review_agent=None), "roles", "for review_agent"),
        (_role("delivery_agent", model="wb-large-7"), "roles", "the app for delivery_agent"),
        (_role("review_agent", host_key="auditor"), "roles", "Choose the model for review_agent"),
        (
            _role("review_agent", host_key="auditor", model="unknown"),
            "roles",
            "'unknown' is not in",
        ),
        (_role("review_agent", host_key="nowhere", model="m"), "roles", "'nowhere' does not"),
        (_role("review_agent_b", host_key="auditor"), "roles", "the model for review_agent_b"),
        (_pinned("v99.0.0"), "presets", "which is not installed"),
        (_pinned(f"v0.7.34 sha256:{'0' * 64}"), "presets", "unknown SHA-256"),
        (_pinned(f"v0.7.34, digest: `{'0' * 63}`"), "presets", "unknown SHA-256"),
        (_pinned("v99.0.0 (required)", "Preset:"), "presets", "which is not installed"),
        (
            _pinned(f"v0.7.34, SHA-256 {'0' * 64}.", "StackOS source"),
            *("presets", "unknown SHA-256"),
        ),
        (
            _pinned(f"v0.7.34 is {'0' * 64}, its SHA-256 is {'1' * 64}"),
            "presets",
            "unknown SHA-256",
        ),
        # Lines up to the next blank one or the next preset still belong to this one.
        (
            _pinned(f"v0.7.34\n# Workflow: x\n# Owner: y\n# SHA-256:\n# {'0' * 64}", "# Preset:"),
            *("presets", "unknown SHA-256"),
        ),
        (_pinned(f"v0.7.34\nchecksum {'0' * 64}"), "presets", "unknown SHA-256"),
        (_pinned(f"v0.7.34\nStackOS source SHA-256 {'0' * 64}"), "presets", "unknown SHA-256"),
        (_pinned(f"v0.7.34\nThis preset: SHA 256 {'0' * 63}"), "presets", "unknown SHA-256"),
        (
            _pinned(f"v0.7.34\nSHA-256 of the canonical JSON that StackOS wrote: {'0' * 64}"),
            *("presets", "unknown SHA-256"),
        ),
        (_pinned("v99.0.0`", "**Preset**: `"), "presets", "not installed"),
        # Role files are read as written, so a line break may be an escape.
        (_pinned("v0.7.34\\nPreset: stackos.sdlc.planning v99.0.0"), "presets", "not installed"),
        (lambda w: w.extend(preset_floors={"stackos.sdlc.delivery": "99.0.0"}), "presets", "older"),
        (lambda w: w.extend(action="ticketry.gone"), "queue", "ticketry.gone.board"),
        (lambda w: w.list_repository(), "gate", "declares no proof"),
        (lambda w: w.list_repository(gateCommand=["/nonexistent/proof"]), "gate", "not installed"),
        (lambda w: w.list_repository(gateCommand=["./proof.sh"]), "gate", "not committed"),
        (lambda w: w.list_repository(projectId=999), "binding", "bound to 0"),
        (lambda w: _change_project(w, is_active=False), "binding", "bound to 0"),
        (lambda w: _change_project(w, cleanup_json={"status": "x"}), "binding", "bound to 0"),
        (lambda w: w.extend(enabled=False), "workflow", "disabled for this project"),
        (lambda w: w.extend(max_files=0), "workflow", "max_files: 0 is less than the minimum"),
        (lambda w: w.extend(max_files=None), "workflow", "max_files: None is not of type"),
        (lambda w: w.extend(max_iterations=11), "workflow", "max_iterations: 11 is greater than"),
        (
            lambda w: w.extend(draft_pr_commands=["gh"]),
            "workflow",
            "draft_pr_commands: ['gh'] is not of",
        ),
        (
            lambda w: w.extend(preset_floors=["x"]),
            "workflow",
            "preset_floors: ['x'] is not of type",
        ),
        (lambda w: w.extend(working_state="Todo"), "workflow", "must differ from queue_state"),
        (
            lambda w: (
                git(w.root, "remote", "rename", "origin", "one"),
                git(w.root, "remote", "add", "two", str(w.remote)),
            ),
            *("repository", "No single Git remote"),
        ),
        (
            lambda w: git(w.root, "remote", "set-url", "origin", "/elsewhere.git"),
            *("repository", "No single Git remote"),
        ),
        (
            lambda w: git(w.root, "remote", "set-url", "--push", "origin", "/elsewhere.git"),
            *("repository", "pushes to a different repository"),
        ),
        (
            lambda w: git(w.root, "update-ref", "-d", "refs/remotes/origin/trunk"),
            *("repository", "rev-parse failed"),
        ),
    ],
)
def test_offline_preflight_never_passes_an_incomplete_project(
    world: World, change: Callable[[World], Any], check: str, problem: str
) -> None:
    change(world)
    report = world.runner().preflight("sample", offline=True)
    assert not report["ok"]
    assert problem in _failures(report)[check], report


def test_a_project_that_does_not_match_never_makes_another_one_the_choice(
    world: World, tmp_path: Path
) -> None:
    world.tracker.add("ZED-7")
    other = world.second(tmp_path)
    other.rename(tmp_path / "moved")
    report = world.runner().preflight(offline=True)
    assert not report["projects"]["other"]["ready"] and report["projects"]["sample"]["ready"]
    with pytest.raises(headless.ActionRequired, match="other"):
        world.runner().deliver("ZED-7")
    assert world.launches == []


def test_a_folder_shared_by_two_projects_needs_the_project_named(world: World) -> None:
    world.bind(project_id=_other_project(world))
    report = world.runner().preflight(offline=True)
    assert "bound to 2" in _failures(report)["binding"]
    assert world.runner().preflight("sample", offline=True)["ok"]


def test_two_projects_never_take_issues_from_one_queue(world: World, tmp_path: Path) -> None:
    world.tracker.add("ZED-7")
    world.second(tmp_path)
    ticks = world.runner().watch_once()
    assert {tick["status"] for tick in ticks.values()} == {"ACTION_REQUIRED"}
    assert "takes the same issues" in ticks["sample"]["checks"]["queue"]["detail"]
    assert world.launches == []
    world.extend(queue_label="sample-only")
    assert world.runner().preflight(offline=True)["ok"]


def test_watch_takes_no_issue_for_a_repository_that_is_not_listed(world: World) -> None:
    world.tracker.add("ZED-7")
    world.repos_file.unlink()
    (world.root / "Makefile").write_text("check:\n\tpython3 proof.py\n", encoding="utf-8")
    git(world.root, "add", "-A")
    git(world.root, "commit", "-qm", "Declare a proof")
    git(world.root, "push", "-q")
    (tick,) = world.runner().watch_once("sample").values()
    assert "List this repository in repos.yaml" in tick["detail"]
    assert world.launches == []
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"


def test_the_binding_that_was_used_last_names_the_remote(world: World) -> None:
    world.tracker.add("ZED-7")
    fork = world.remote.with_name("fork.git")
    git(world.root, "clone", "-q", "--bare", str(world.remote), str(fork))
    git(world.root, "remote", "add", "fork", str(fork))
    git(world.root, "fetch", "-q", "fork")
    git(world.root, "remote", "set-head", "fork", "trunk")
    long_ago = datetime(2020, 1, 1)
    world.bind(git_remote_url=str(fork), when=long_ago)
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"
    assert world.published("ZED-7") and git(fork, "for-each-ref", "refs/heads/stackos") == ""


def test_an_unlisted_project_uses_its_primary_folder_or_else_the_latest(world: World) -> None:
    clone = world.root.with_name("clone")
    git(world.root.parent, "clone", "-q", str(world.remote), str(clone))
    world.bind(last_known_root=str(clone), git_remote_url=str(world.remote))
    world.repos_file.unlink()
    assert list(world.runner().preflight("sample", offline=True)["projects"]) == [str(clone)]
    with world.session() as session:
        first = session.exec(select(WorkspaceBinding.id).order_by(WorkspaceBinding.id)).first()  # type: ignore[arg-type]
    _change_project(world, primary_workspace_binding_id=first)
    assert list(world.runner().preflight("sample", offline=True)["projects"]) == [str(world.root)]


def test_one_project_with_odd_settings_does_not_stop_the_others(
    world: World, tmp_path: Path
) -> None:
    world.second(tmp_path)
    world.tracker.add("ZED-7", tags=("sample-only",))
    world.tracker.labels.append("sample-only")
    world.extend(queue_label="sample-only")
    first, world.project_id = world.project_id, world.project_id + 1
    world.extend(draft_pr_commands={"": ["not", "a", "mapping"]})
    world.project_id = first
    ticks = world.runner().watch_once()
    assert (ticks["other"]["status"], ticks["sample"]["status"]) == ("failed", "published")


def test_derived_gate_disappearing_on_the_new_base_stops_before_the_builder(
    world: World, tmp_path: Path
) -> None:
    world.tracker.add("ZED-7")
    world.list_repository()
    (world.root / "Makefile").write_text("check:\n\tpython3 proof.py\n", encoding="utf-8")
    git(world.root, "add", "-A")
    git(world.root, "commit", "-qm", "Declare a proof")
    git(world.root, "push", "-q")
    assert world.runner().preflight("sample", offline=True)["ok"]

    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(world.remote), str(other))
    git(other, "rm", "-q", "Makefile")
    git(
        other, "-c", "user.name=x", "-c", "user.email=x@example.invalid", "commit", "-qm", "Drop it"
    )
    git(other, "push", "-q")

    refused = world.runner().deliver("ZED-7", "sample")
    assert refused["outcome"] == "ACTION_REQUIRED"
    assert "declares no proof" in refused["checks"]["gate"]["detail"]
    assert world.launches == [] and world.tracker.ticket("ZED-7")["stage"] == "Todo"


def test_the_derived_gate_is_the_one_on_the_new_base(world: World) -> None:
    world.tracker.add("ZED-7")
    world.list_repository()
    for name in ("check", "verify"):
        base = git(world.root, "rev-parse", "HEAD")
        (world.root / "Makefile").write_text(f"{name}:\n\tpython3 proof.py\n", encoding="utf-8")
        git(world.root, "add", "-A")
        git(world.root, "commit", "-qm", f"Declare {name}")
        git(world.root, "push", "-q")
    git(world.root, "update-ref", "refs/remotes/origin/trunk", base)
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"
    (note,) = world.tracker.cards("ZED-7", "Delivery Note")
    assert "`make verify`" in note
    assert git(world.remote, "rev-parse", "stackos/ZED-7^") == git(world.root, "rev-parse", "HEAD")


def test_a_changed_pin_on_the_new_base_is_checked_before_the_builder(
    native_role: World, tmp_path: Path
) -> None:
    native_role.tracker.add("ZED-7")
    plan_base = git(native_role.root, "rev-parse", "origin/trunk")
    _commit_role(native_role, "0.0.1")
    git(native_role.root, "update-ref", "refs/remotes/origin/trunk", plan_base)
    refused = native_role.runner().deliver("ZED-7", "sample")
    assert "older than" in refused["checks"]["presets"]["detail"]
    assert native_role.launches == []


# ---- role files are read from the committed base ------------------------------


GUARD = ".codex/agents/guard.toml"


def _role_file(version: str) -> str:
    model = hosts._definition_by_key("codex").policy.agent_execution.models[0]  # type: ignore[union-attr]
    return (
        f"# Source preset: stackos.sdlc.delivery v{version}\n"
        f'name = "builder"\ndescription = "Builds."\nmodel = "{model}"\n'
        'developer_instructions = """Build the committed way."""\n'
    )


@pytest.fixture
def native_role(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """Give the builder a role file, on the one native host that supports them."""
    known = hosts._definitions
    monkeypatch.setattr(
        hosts,
        "_definitions",
        lambda: tuple(
            replace(
                item,
                cli=lambda _root: "/bin/true",
                unattended_cli=lambda _mode: "/bin/true",
                native_models=None,
            )
            if item.policy.host_key == "codex"
            else item
            for item in known()
        ),
    )
    _commit_role(world, "0.7.34")
    path = ".codex/agents/builder.toml"
    world.assign(
        # Saved the way StackOS's own setup does: the reference alone names the app.
        delivery_agent={
            "source_ref": {"host_key": "codex", "native_name": "builder", "source_path": path},
        },
        # Not used by this workflow, but an unattended change to it would still take effect.
        security_agent={
            "source_ref": {"host_key": "codex", "native_name": "guard", "source_path": GUARD},
        },
    )
    return world


def test_offline_preflight_rejects_an_incompatible_codex_pin(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackos.host_mcp.adapters import codex

    _commit_role(world, "0.7.34")
    world.assign(
        delivery_agent={
            "source_ref": {
                "host_key": "codex",
                "native_name": "builder",
                "source_path": ".codex/agents/builder.toml",
            },
        }
    )
    pinned = tmp_path / "local-codex"
    pinned.write_text(
        "#!/bin/sh\n"
        'if [ "$*" = "sandbox --help" ]; then echo "Usage: codex sandbox [OPTIONS] <COMMAND>"; '
        'else touch "$0.unexpected"; exit 1; fi\n',
        encoding="utf-8",
    )
    pinned.chmod(0o700)
    monkeypatch.setenv(codex.CODEX_BIN_ENV, str(pinned))
    report = world.runner().preflight("sample", offline=True)
    assert "No compatible codex CLI" in _failures(report)["roles"]
    assert not (tmp_path / "local-codex.unexpected").exists() and not world.launches


def _commit_role(world: World, version: str) -> None:
    """Publish the builder's role file, given its pinned version or its whole text."""
    role = world.root / ".codex/agents/builder.toml"
    role.parent.mkdir(parents=True, exist_ok=True)
    text = version if "\n" in version else _role_file(version)
    role.write_text(text, encoding="utf-8")
    git(world.root, "add", "-A")
    git(world.root, "commit", "-qm", "Change the role")
    git(world.root, "push", "-q")


@pytest.mark.parametrize("ascii_only", [True, False])
@pytest.mark.parametrize(
    "line",
    [
        "Preset: stackos.sdlc.delivery v0.7.34 (required)",
        "- **Source preset:** `stackos.sdlc.delivery` `v0.7.34`",
        "Preset: `stackos.sdlc.delivery` v0.7.34",
        # TOML allows a line break to be written as an escape.
        r"Be careful.\nPreset: stackos.sdlc.delivery v0.7.34",
        # Only a labelled value claims to be the preset's checksum, and only in its own paragraph.
        "Preset: stackos.sdlc.delivery v0.7.34\nTested on commit " + "c" * 64,
        "Preset: stackos.sdlc.delivery v0.7.34\n\nFixture SHA-256 " + "c" * 64,
        "Preset: stackos.sdlc.delivery v0.7.34\nAdapted away from preset: old.flow v0.1.0",
        "Preset: stackos.sdlc.delivery v0.7.34\nCheck the SHA-256 of every download",
        "Preset: stackos.sdlc.delivery v0.7.34\nCheck the SHA-256 first.\nBuilt it.\n" + "c" * 64,
        "StackOS source stackos.sdlc.delivery v0.7.35, SHA-256 {sha}.",
        # The second preset's checksum does not belong to the first one.
        "Preset: stackos.sdlc.planning v0.3.1\nStackOS source stackos.sdlc.delivery v0.7.35 "
        "SHA-256 {sha}",
        "Preset: stackos.sdlc.planning v0.3.1\nPreset: stackos.sdlc.delivery v0.7.35 SHA-256 {sha}",
    ],
)
def test_a_role_file_may_name_its_preset_in_any_known_wording(
    native_role: World, line: str, ascii_only: bool
) -> None:
    preset = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery", repo_root=".").preset
    text = json.dumps(
        preset.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=ascii_only,
    )
    line = line.format(sha=hashlib.sha256(text.encode()).hexdigest())
    unnamed = _role_file("0.7.34").split("\n", 1)[1]
    _commit_role(native_role, unnamed.replace("Build the", f"{line}\nBuild the"))
    report = native_role.runner().preflight("sample", offline=True)
    assert report["ok"], _failures(report)

    _commit_role(native_role, unnamed)
    failures = _failures(native_role.runner().preflight("sample", offline=True))
    assert "names no" in failures["presets"]


@pytest.mark.parametrize(
    "prose",
    [
        "Read the StackOS source checkout v3.0.8 first.",
        "Use the ESLint preset: airbnb 19.0.4.",
        "preset:\n  version 1.2.3",
        "This was adapted away from preset: old.flow v0.1.0.",
    ],
)
def test_ordinary_text_is_not_read_as_a_preset(world: World, prose: str) -> None:
    role = {"name": "b", "host_key": "workbench", "model": "wb-large-7"}
    world.assign(delivery_agent={**role, "instructions": prose})
    report = world.runner().preflight("sample", offline=True)
    assert report["ok"], _failures(report)


def test_a_checksum_belongs_to_its_own_version(world: World) -> None:
    preset = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery", repo_root=".").preset
    current = _digest(preset.model_dump(mode="json"))
    _pinned(f"v0.7.35 sha256:{current}")(world)
    assert world.runner().preflight("sample", offline=True)["ok"]
    _pinned(f"v0.3.1 sha256:{current}")(world)
    failures = _failures(world.runner().preflight("sample", offline=True))
    assert "unknown SHA-256" in failures["presets"]

    # Project setup recorded what that earlier version contained.
    source = {"key": "stackos.sdlc.delivery", "version": "0.3.1", "digest": "a" * 64}
    with world.session() as session:
        session.add(
            ProjectSetupReceipt(
                project_id=world.project_id,
                workflow_key="engineering.tracked-delivery",
                successful_json={"verification": {"sources": [source]}},
            )
        )
        session.commit()
    _pinned(f"v0.3.1 sha256:{'a' * 64}")(world)
    assert world.runner().preflight("sample", offline=True)["ok"]


def test_preset_pins_come_from_the_base_branch_not_the_dirty_checkout(native_role: World) -> None:
    role = native_role.root / ".codex/agents/builder.toml"
    role.write_text(_role_file("0.0.1").replace("committed", "dirty"), encoding="utf-8")
    runner = native_role.runner()
    with runner.session() as session:
        (target,), _ = runner.targets(session, "sample")
        plan, checks = runner.plan(session, target, True)
    assert plan is not None, checks
    assert plan.roles["delivery_agent"]["instructions"].startswith("Build the committed way.\n\n")
    assert plan.declared == {".codex/agents/builder.toml", GUARD}

    # Nothing in the checkout matters, not even whether the file can be read at all.
    role.write_text("not a role", encoding="utf-8")
    assert runner.preflight("sample", offline=True)["ok"]

    unknown = _role_file("0.7.34").replace('model = "', 'model = "unknown-')
    _commit_role(native_role, unknown)
    role.write_text(_role_file("0.7.34"), encoding="utf-8")
    assert "unknown-" in _failures(runner.preflight("sample", offline=True))["roles"]

    reader = _role_file("0.7.34").replace("model =", 'sandbox_mode = "read-only"\nmodel =')
    _commit_role(native_role, reader)
    assert "cannot write files" in _failures(runner.preflight("sample", offline=True))["roles"]

    _commit_role(native_role, "0.0.1")
    role.write_text(_role_file("0.7.34"), encoding="utf-8")
    failures = _failures(runner.preflight("sample", offline=True))
    assert "older than" in failures["presets"]

    role.rename(role.with_name("real.toml"))
    role.symlink_to("real.toml")
    git(native_role.root, "add", "-A")
    git(native_role.root, "commit", "-qm", "Link the role")
    git(native_role.root, "push", "-q")
    failures = _failures(runner.preflight("sample", offline=True))
    assert "not committed on the base branch" in failures["roles"]


# ---- mutual exclusion ---------------------------------------------------------


def _daemon_task(world: World, project_id: int, delivery: dict[str, Any]) -> None:
    with world.session() as session:
        tracker = TaskTracker(project_id=project_id, key="other", name="Other")
        session.add(tracker)
        session.flush()
        assert tracker.id is not None
        session.add(
            TrackerTask(
                tracker_id=tracker.id,
                project_id=project_id,
                key="daemon-task",
                title="Daemon work",
                status=TrackerItemStatus.IN_PROGRESS,
                source_kind=TrackerSourceKind.MANUAL,
                metadata_json={"delivery": delivery},
            )
        )
        session.commit()


def _other_project(world: World) -> int:
    with world.session() as session:
        project = Project(slug="o", name="Other", domain="", locale="en-US", is_active=True)
        session.add(project)
        session.commit()
        assert project.id is not None
        return project.id


def test_daemon_delivery_in_the_project_or_checkout_blocks_everything(world: World) -> None:
    world.tracker.add("ZED-7")
    _daemon_task(world, world.project_id, {"status": "running", "project_dir": "/elsewhere"})
    for dry_run in (True, False):
        with pytest.raises(SliceLeaseConflictError, match="already working"):
            world.runner().deliver("ZED-7", "sample", dry_run=dry_run)
    assert _untouched(world) and world.launches == []
    assert world.runner().watch_once()["sample"]["status"] == "busy"


@pytest.mark.parametrize("folder", ["", "nested"])
def test_a_reserved_slot_on_an_overlapping_path_blocks(world: World, folder: str) -> None:
    world.tracker.add("ZED-7")
    path = str(world.root / folder)
    delivery = {"status": "stopped", "slot_reserved": True, "project_dir": path}
    _daemon_task(world, _other_project(world), delivery)
    with pytest.raises(SliceLeaseConflictError):
        world.runner().deliver("ZED-7", "sample")
    assert _untouched(world)


def test_daemon_work_in_another_worktree_of_the_repository_blocks(world: World) -> None:
    world.tracker.add("ZED-7")
    beside = world.root.with_name("beside")
    git(world.root, "worktree", "add", "-q", "--detach", str(beside))
    _daemon_task(world, _other_project(world), {"status": "running", "project_dir": str(beside)})
    with pytest.raises(SliceLeaseConflictError):
        world.runner().deliver("ZED-7", "sample")


def test_an_active_project_setup_blocks(world: World) -> None:
    world.tracker.add("ZED-7")
    with world.session() as session:
        row = AgentRequest(
            project_id=world.project_id,
            request_key="setup",
            title="Setup",
            source_kind="project_setup",
            status=AgentRequestStatus.CLAIMED,
            attention_status=AgentRequestAttentionStatus.READ,
        )
        session.add(row)
        session.flush()
        managed = {
            **{"slot_reserved": True, "admission_id": "a"},
            "settings": {"project_dir": "/elsewhere"},
        }
        row.metadata_json = {
            "project_setup": {
                **{"entry_kind": "managed_ui", "status": "running", "managed": managed},
                **{"project_id": world.project_id, "request_id": row.id},
            }
        }
        session.commit()
    with pytest.raises(SliceLeaseConflictError):
        world.runner().deliver("ZED-7", "sample")
    assert _untouched(world)


def test_a_database_error_is_never_read_as_idle(world: World) -> None:
    world.tracker.add("ZED-7")
    with world.session() as session:
        session.exec(text("ALTER TABLE tracker_tasks RENAME TO moved"))  # type: ignore[call-overload]
        session.commit()
    with pytest.raises(OperationalError):
        world.runner().deliver("ZED-7", "sample")
    assert _untouched(world) and world.launches == []


def test_daemon_work_that_starts_during_a_run_stops_the_publication(world: World) -> None:
    world.tracker.add("ZED-7")

    def approve_late(project_dir: Path, prompt: str) -> dict[str, Any]:
        _daemon_task(world, world.project_id, {"status": "queued", "project_dir": "/elsewhere"})
        return approve(project_dir, prompt)

    world.turns["auditor"] = [approve_late]
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked" and "already working" in result["reason"]
    assert world.published("ZED-7") is None


def test_a_damaged_lease_store_stops_the_whole_watch(world: World) -> None:
    world.tracker.add("ZED-7")
    store = world.runner().leases.store
    world.runner().leases.acquire(common_dir(world.root), "ZED-1", 1).release()
    store.path.write_text("{", encoding="utf-8")
    with pytest.raises(SliceLeaseCorruptError):
        world.runner().watch_once()


def test_no_question_is_asked_once_the_lease_is_lost(world: World) -> None:
    world.tracker.add("ZED-7")
    store = world.runner().leases.store

    def damage(project_dir: Path, prompt: str) -> dict[str, Any]:
        store.path.write_text("{", encoding="utf-8")
        return approve(project_dir, prompt)

    world.turns["auditor"] = [damage]
    with pytest.raises(SliceLeaseError):
        world.runner().deliver("ZED-7", "sample")
    assert world.tracker.cards("ZED-7", "Decision Card") == []
    assert world.published("ZED-7") is None


def test_a_run_in_progress_is_busy_not_stopped(world: World) -> None:
    world.tracker.add("ZED-7")
    seen: list[str] = []

    def look(project_dir: Path, prompt: str) -> dict[str, Any]:
        seen.append(world.runner().watch_once()["sample"]["status"])
        return append_line(project_dir, prompt)

    world.turns["workbench"] = [look]
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"
    assert seen == ["busy"]


def test_a_stop_request_is_raised_but_nohup_is_respected() -> None:
    handled = signal.getsignal(signal.SIGTERM)
    terminal = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with pytest.raises(KeyboardInterrupt, match="SIGTERM"), headless.stoppable():
            os.kill(os.getpid(), signal.SIGHUP)
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
        assert signal.getsignal(signal.SIGTERM) == handled
    finally:
        signal.signal(signal.SIGHUP, terminal)


def test_a_held_lease_blocks_a_dry_run_and_is_a_busy_watch_tick(world: World) -> None:
    world.tracker.add("ZED-7")
    runner = world.runner()
    with runner.leases.acquire(common_dir(world.root), "ZED-1", world.project_id):
        with pytest.raises(SliceLeaseConflictError):
            runner.deliver("ZED-7", "sample", dry_run=True)
        assert runner.watch_once()["sample"]["status"] == "busy"
    assert _untouched(world)
    assert runner.deliver("ZED-7", "sample", dry_run=True)["outcome"] == "dry_run"
    assert _untouched(world) and world.launches == []
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"


# ---- gate, review and jail ----------------------------------------------------


def _finding(project_dir: Path, _prompt: str) -> dict[str, Any]:
    serious = {"severity": "P1", "title": "Loses data", "detail": "The first line is gone."}
    return {**approve(project_dir, ""), "findings": [serious]}


def test_failed_proof_and_serious_findings_return_to_the_builder(world: World) -> None:
    world.tracker.add("ZED-7")
    world.turns["workbench"] = [_write("app.txt", "broken\n"), _write("app.txt", "one\nfixed\n")]
    world.turns["workbench"].append(append_line)
    world.turns["auditor"] = [_finding]

    result = world.runner().deliver("ZED-7", "sample")

    assert result["outcome"] == "published"
    builds = [prompt for host, prompt in world.prompts if host == "workbench"]
    assert "exited with 3" in builds[1]
    assert "Loses data" in builds[2]
    assert git(world.root, "rev-list", "--count", f"trunk..{result['commit']}") == "1"


def test_a_finding_survives_a_failed_proof_in_between(world: World) -> None:
    world.tracker.add("ZED-7")
    world.turns["auditor"] = [_finding]
    world.turns["workbench"] = [append_line, _write("app.txt", "broken\n"), append_line]
    world.runner().deliver("ZED-7", "sample")
    third = [prompt for host, prompt in world.prompts if host == "workbench"][2]
    assert "exited with 3" in third and "Loses data" in third


def test_files_git_refuses_go_back_to_the_builder(world: World) -> None:
    world.tracker.add("ZED-7")

    def leftover(project_dir: Path, prompt: str) -> dict[str, Any]:
        git(project_dir, "init", "-q", "fixture")
        return append_line(project_dir, prompt)

    def tidy(project_dir: Path, _prompt: str) -> dict[str, Any]:
        shutil.rmtree(project_dir / "fixture")
        return {"status": "ready", "summary": "Removed it.", "question": ""}

    world.turns["workbench"] = [leftover, tidy]
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"
    assert "fixture" in world.prompts[1][1]


def test_a_push_redirected_between_stages_is_caught(world: World) -> None:
    world.tracker.add("ZED-7")
    elsewhere = world.remote.with_name("elsewhere.git")
    git(world.root, "init", "-q", "--bare", str(elsewhere))
    record = headless.Delivery._record

    def redirect(delivery: headless.Delivery, name: str, **facts: Any) -> None:
        record(delivery, name, **facts)
        if name == "decision_iter_1":
            git(world.root, "config", f"url.{elsewhere}.insteadOf", str(world.remote))

    world.patch.setattr(headless.Delivery, "_record", redirect)
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked" and "Protected files" in result["reason"]
    assert git(elsewhere, "for-each-ref") == ""


def test_headless_deliver_supplies_the_patch_and_preserves_both_review_attempts(
    world: World,
) -> None:
    world.tracker.add("ZED-7")
    denied = AgentRunResult(
        0,
        thread_id="denied",
        error=headless.reviews.MISSING_STRUCTURED_OUTPUT,
        raw_text="private event text",
        diagnostics=[{"code": "tool_permission_denied", "source": "antigravity.tool", "count": 2}],
    )

    def review(_folder: Path, prompt: str) -> dict[str, Any]:
        # Use only the inline evidence. This host cannot ask Git or read the worktree.
        assert "tool was denied" in prompt
        assert "diff --git a/app.txt b/app.txt" in prompt and " one\n+two\n" in prompt
        assert "Inspect `git diff" not in prompt
        commit = prompt.split("Candidate commit: ")[1].splitlines()[0]
        return {
            "candidate_commit": commit,
            "verdict": "PASS",
            "summary": "Line added",
            "findings": [],
        }

    # This role must not collide with the first reviewer's retry.
    world.assign(
        review_agent_attempt_2={
            "name": "other",
            "instructions": "Judge.",
            "host_key": "auditor",
            "model": "aud-fine-2",
        }
    )
    world.turns["auditor"] = [lambda _dir, _text: denied, review, approve]
    world.patch.setattr(headless, "Runner", world.runner)
    invoked = CliRunner().invoke(cli, ["headless", "deliver", "ZED-7", "--project", "sample"])
    assert invoked.exit_code == 0, (invoked.output, invoked.exception)
    commit = world.published("ZED-7")
    assert commit and commit == json.loads(invoked.stdout)["commit"]
    assert len(world.prompts) == 4 and " one\n+two\n" in world.prompts[1][1]
    records = {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in (world.root / ".stackos").rglob("review_iter_1_review_agent*.json")
    }
    first = records["review_iter_1_review_agent"]
    second = records["review_iter_1_review_agent.attempt-2"]
    assert records["review_iter_1_review_agent_attempt_2"]["session"] == "auditor-4"
    assert first["candidate_commit"] == second["candidate_commit"] == commit
    assert (first["attempt"], first["session"], first["exit_code"]) == (1, "denied", 0)
    assert first["diagnostics"] == denied.diagnostics and first["result"] is None
    assert (second["attempt"], second["session"], second["result"]["verdict"]) == (
        2,
        "auditor-3",
        "PASS",
    )
    assert "private event text" not in str(first) and "diff --git" not in str(second)


@pytest.mark.parametrize(
    "data",
    [
        b"hidden\x00",
        b"hidden\xff",
        b"hidden" * 22000,
        b"ghp_" + b"X" * 36,
        b"  password: hidden",
        b"hidden\r\n",
    ],
    ids=["nul", "encoding", "large", "token", "yaml", "carriage-return"],
)
def test_review_never_inlines_a_partial_or_sensitive_patch(world: World, data: bytes) -> None:
    world.tracker.add("ZED-7")
    world.list_repository(gateCommand=[sys.executable, "-c", "pass"], maxDiffLines=2000)

    def write(project: Path, prompt: str) -> dict[str, Any]:
        (project / "proof-data").write_bytes(data)
        return append_line(project, prompt)

    world.turns["workbench"] = [write]
    world.turns["auditor"] = [lambda _dir, _prompt: AgentRunResult(1, error="offline")] * 2
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked"
    assert len(world.prompts) == 3
    for _, prompt in world.prompts[1:]:
        assert "Inspect `git diff" in prompt and "diff --git" not in prompt
        assert "hidden" not in prompt and "X" * 36 not in prompt


def test_one_unavailable_reviewer_parks_and_never_publishes(world: World) -> None:
    world.tracker.add("ZED-7")
    offline = AgentRunResult(
        1, error="connection refused: native event text", raw_text="native event text"
    )
    world.turns["auditor"] = [lambda _dir, _prompt: offline] * 2

    result = world.runner().deliver("ZED-7", "sample")

    assert result["outcome"] == "parked"
    assert "review_transport_blocked" in result["reason"]
    receipts = list((world.root / ".stackos").rglob("review_iter_1_review_agent*.json"))
    assert len(receipts) == 2
    for path in receipts:
        error = json.loads(path.read_text(encoding="utf-8"))["error"]
        assert "connection refused" in error and "native event text" not in error
    assert world.published("ZED-7") is None
    assert "needs-owner" in world.tracker.ticket("ZED-7")["tags"]
    assert len(world.tracker.cards("ZED-7", "Decision Card")) == 1


def test_a_proof_that_edits_the_candidate_does_not_count(world: World) -> None:
    world.tracker.add("ZED-7")
    world.extend(max_iterations=1)
    script = "open('app.txt', 'a').write('changed by the proof')"
    world.list_repository(gateCommand=[sys.executable, "-c", script])
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked"
    (card,) = world.tracker.cards("ZED-7", "Decision Card")
    assert "does not count" in card
    assert world.published("ZED-7") is None


def test_a_reviewer_that_edits_the_candidate_does_not_count(world: World) -> None:
    world.tracker.add("ZED-7")

    def meddle(project_dir: Path, prompt: str) -> dict[str, Any]:
        verdict = approve(project_dir, prompt)
        (project_dir / "app.txt").write_text("changed by the reviewer\n", encoding="utf-8")
        return verdict

    world.turns["auditor"] = [meddle]
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked" and "review_invalid" in result["reason"]
    assert world.published("ZED-7") is None


def test_a_review_inside_the_builders_session_does_not_count(world: World) -> None:
    world.tracker.add("ZED-7")

    def same_session(project_dir: Path, prompt: str) -> AgentRunResult:
        verdict = approve(project_dir, prompt)
        return AgentRunResult(0, result=verdict, thread_id="workbench-1", raw_text="")

    world.turns["auditor"] = [same_session] * 2
    result = world.runner().deliver("ZED-7", "sample")
    assert result["outcome"] == "parked" and "review_invalid" in result["reason"]


def test_a_redirected_run_folder_is_refused(world: World, tmp_path: Path) -> None:
    world.tracker.add("ZED-7")
    (tmp_path / "outside").mkdir()
    (world.root / ".stackos").mkdir()
    (world.root / ".stackos/runs").symlink_to(tmp_path / "outside")
    with pytest.raises(headless.JailViolation, match="redirected"):
        world.runner().deliver("ZED-7", "sample")
    assert world.launches == [] and world.tracker.ticket("ZED-7")["stage"] == "Todo"


def test_a_proof_stopped_at_its_time_limit_fails_whatever_it_returns(world: World) -> None:
    world.tracker.add("ZED-7")
    world.extend(max_iterations=1)
    children = SliceLease.children
    world.patch.setattr(SliceLease, "children", lambda self, _limit: children(self, 3.0))
    calm = "import signal, time; signal.signal(15, lambda *_: exit(0)); time.sleep(30)"
    world.list_repository(gateCommand=[sys.executable, "-c", calm])
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "parked"
    (card,) = world.tracker.cards("ZED-7", "Decision Card")
    assert "reached its time limit" in card


def test_the_proof_finds_programs_exactly_as_the_operator_would(world: World) -> None:
    world.tracker.add("ZED-7")
    script = world.root / "proof.sh"
    script.write_text(f'#!/bin/sh\n[ "$PATH" = "{os.environ["PATH"]}" ]\n', encoding="utf-8")
    script.chmod(0o755)
    git(world.root, "add", "-A")
    git(world.root, "commit", "-qm", "Add a proof")
    git(world.root, "push", "-q")
    world.list_repository(gateCommand=["./proof.sh"])
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"


def test_a_draft_request_is_opened_with_the_configured_command(world: World) -> None:
    world.tracker.add("ZED-7")
    script = (
        "import sys; title, body = sys.argv[1:3]; "
        "assert title.startswith('ZED-7') and 'Proof passed' in open(body).read(); "
        "print('https://forge.example/requests/' + sys.argv[3])"
    )
    values = ["{title}", "{body_file}", "{branch}"]
    create = [sys.executable, "-c", script, *values]
    world.extend(draft_pr_commands={"": {"probe": ["/usr/bin/false"], "create": create}})
    assert "false failed" in _failures(world.runner().preflight("sample"))["remote origin"]
    result = world.runner().deliver("ZED-7", "sample")
    assert result["url"] == "https://forge.example/requests/stackos/ZED-7"
    assert result["url"] in world.tracker.cards("ZED-7", "Delivery Note")[0]


def test_two_of_three_reviewers_publish_with_a_note(world: World) -> None:
    world.tracker.add("ZED-7")
    more = {"name": "r", "instructions": "Judge.", "host_key": "auditor", "model": "aud-fine-2"}
    world.assign(review_agent_b=more, review_agent_c=more)
    offline = AgentRunResult(1, error="connection refused")
    world.turns["auditor"] = [approve, approve, *[lambda _dir, _prompt: offline] * 2]
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"
    (note,) = world.tracker.cards("ZED-7", "Delivery Note")
    assert "missing reviewer (unavailable: review_agent_c: review_iter_1_review_agent_c" in note
    assert "connection refused" not in note, "an app's own words stay on this machine"


def test_touched_control_files_stop_the_project_until_a_person_looks(world: World) -> None:
    world.tracker.add("ZED-7")
    world.tracker.add("ZED-8")
    world.turns["workbench"] = [_write(".stackos/settings.json", "{}")]
    runner = world.runner()

    result = runner.deliver("ZED-7", "sample")

    assert result["outcome"] == "parked" and "Protected files" in result["reason"]
    world.tracker.say("ZED-7", OWNER, "Go on")
    tick = runner.watch_once()["sample"]
    assert tick["status"] == "blocked" and "ZED-7" in tick["parked_needs_attention"]
    ticket = world.tracker.tickets.pop("t-ZED-7")
    assert runner.watch_once()["sample"]["status"] == "blocked", "not even an unreadable issue"
    world.tracker.tickets["t-ZED-7"] = ticket
    assert len(world.launches) == 1

    # A person may still name the issue. What the stopped run left behind is not continued.
    assert runner.deliver("ZED-7", "sample")["outcome"] == "published"
    prompt = world.prompts[1][1]
    assert "is saved as refs/stackos/ZED-7/" in prompt and "still in this folder" not in prompt

    world.tracker.ticket("ZED-7")["stage"] = "Done"
    assert runner.watch_once()["sample"]["delivery"]["issue"] == "ZED-8"


def test_run_records_and_comments_carry_no_credentials(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.tracker.add("ZED-7")
    monkeypatch.setenv("LINEAR_API_KEY", "controller-only-value")
    monkeypatch.setenv("PAYMENT_KEY", "operator-payment-value")
    world.extend(max_iterations=1)
    leak = (
        "import os; print('Authorization: Bearer abc123def456ghi789', "
        "os.environ.get('LINEAR_API_KEY'), 'controller-only-value', "
        "'gh' + 'p_' + 'a' * 36, os.environ['PAYMENT_KEY'], 'db://user:hunter2x@host/x'); "
        "raise SystemExit(1)"
    )
    world.list_repository(gateCommand=[sys.executable, "-c", leak])
    world.runner().deliver("ZED-7", "sample")

    (gate,) = (world.root / ".stackos").rglob("gate_iter_1.json")
    (card,) = world.tracker.cards("ZED-7", "Decision Card")
    output = json.loads(gate.read_text(encoding="utf-8"))["output"]
    assert " None " in output, "the proof must not inherit controller credentials"
    assert "@host/x" in output and "@host/x" not in card, "the output itself stays here"
    for stored in (output, card):
        assert "abc123def456ghi789" not in stored
        assert "controller-only-value" not in stored
        assert "a" * 36 not in stored
        assert "operator-payment-value" not in stored
        assert "hunter2x" not in stored
    basic = "Authorization: Basic dXNlcjpwYXNzd29yZA=="
    for text_ in (basic, f"> {basic}\n> Accept: */*", {"output": basic}):
        assert "dXNlcjpwYXNzd29yZA" not in str(headless.clean(text_))
    monkeypatch.setenv("POSTGRES_PASSWORD", "postgres")
    plain = "Retry the postgres pool; npm_config_user_agent, sk_learn_compatible_estimator"
    assert headless.clean(plain) == plain
    assert headless.clean({"password": "short", "a": [{"token": 1}]}) == {
        **{"password": "[redacted]", "a": [{"token": "[redacted]"}]}
    }


def test_the_proof_cannot_push_or_use_a_git_host_sign_in(world: World) -> None:
    world.tracker.add("ZED-7")
    script = (
        "import os, subprocess; "
        "found = subprocess.check_output(['git', 'config', '--get-regexp', 'pushinsteadof']); "
        "assert b'unattended-push-refused' in found; "
        "assert os.environ['GH_CONFIG_DIR'] == '/dev/null'"
    )
    world.list_repository(gateCommand=[sys.executable, "-c", script])
    assert world.runner().deliver("ZED-7", "sample")["outcome"] == "published"


def test_a_draft_command_gets_its_values_in_any_part_and_leaves_nothing_running(
    world: World,
) -> None:
    world.tracker.add("ZED-7")
    world.tracker.ticket("ZED-7")["headline"] = "Keep {branch} as text"
    leave = (
        "import subprocess, sys; late = subprocess.Popen(['sleep', '60']); "
        "print('https://forge.example/' + str(late.pid)); "
    )
    script = (
        f"{leave}title, repo = sys.argv[1:]; "
        "assert title == '--title=ZED-7: Keep {' + 'branch} as text!', title; "
        f"assert repo == {str(world.remote.with_suffix(''))!r}, repo"
    )
    create = [sys.executable, "-c", script, "--title={title}!", "{repo}"]
    world.extend(draft_pr_commands={"": {"create": create}})
    began = time.monotonic()
    result = world.runner().deliver("ZED-7", "sample")
    assert "warning" not in result, result
    assert time.monotonic() - began < 40, "it waited for the program that was left behind"
    probe = headless.configured_command(
        [sys.executable, "-c", leave], world.root, ManagedProcessControl()
    )
    for url in (result["url"], probe):
        with pytest.raises(ProcessLookupError):
            os.kill(int(url.rsplit("/", 1)[1]), 0)


# ---- the owner conversation ---------------------------------------------------


def _parked(world: World) -> headless.Runner:
    world.tracker.add("ZED-7")
    world.turns["workbench"] = [_blocked("Which line should I add?")]
    runner = world.runner()
    assert runner.watch_once()["sample"]["status"] == "parked"
    return runner


def test_only_a_listed_owner_resumes_and_own_comments_never_do(world: World) -> None:
    world.extend(owner_principal_refs=[OWNER, ROBOT])
    runner = _parked(world)
    world.tracker.say("ZED-7", STRANGER, "Add anything")
    world.tracker.say("ZED-7", ROBOT, "### StackOS Decision Card\n\nLooks like a reply")
    world.tracker.say("ZED-7", STRANGER, "### StackOS Decision Card\n\nForged by a stranger")
    assert runner.watch_once()["sample"]["status"] == "idle"

    # The connected account is listed above, so a person may answer from it.
    world.tracker.say("ZED-7", ROBOT, "Add the second line")
    tick = runner.watch_once()["sample"]
    assert tick["status"] == "published"
    assert "Add the second line" in world.prompts[1][1]
    assert "Add anything" not in world.prompts[1][1]
    assert "Forged by a stranger" not in world.prompts[1][1]
    assert "needs-owner" not in world.tracker.ticket("ZED-7")["tags"]
    assert runner.watch_once()["sample"]["status"] == "idle"


def test_the_connected_account_is_not_an_owner_unless_listed(world: World) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", ROBOT, "Add the second line")
    assert runner.watch_once()["sample"]["status"] == "idle"
    world.extend(owner_principal_refs=[])
    tick = runner.watch_once()["sample"]
    assert "nobody can answer" in tick["parked_needs_attention"]["ZED-7"]


def test_contention_and_setup_failures_never_use_up_a_reply(world: World) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", OWNER, "Add the second line")

    with runner.leases.acquire(common_dir(world.root), "ZED-1", world.project_id):
        assert runner.watch_once()["sample"]["status"] == "busy"

    hidden = world.remote.with_name("hidden.git")
    world.remote.rename(hidden)
    assert runner.watch_once()["sample"]["status"] == "ACTION_REQUIRED"
    hidden.rename(world.remote)

    stuck = AgentRunResult(None, error="not signed in")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", lambda *_args, **_options: stuck)
        assert "not signed in" in runner.watch_once()["sample"]["detail"]

    assert runner.watch_once()["sample"]["status"] == "published"
    assert "Add the second line" in world.prompts[-2][1]


def test_a_resumed_builder_sees_the_whole_conversation(world: World) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", OWNER, "The second one")
    world.turns["workbench"] = [_blocked("In which case?")]
    assert runner.watch_once()["sample"]["status"] == "parked"
    world.tracker.say("ZED-7", OWNER, "Lower")
    assert runner.watch_once()["sample"]["status"] == "published"
    prompt = world.prompts[2][1]
    parts = ["Which line should I add?", "The second one", "In which case?", "Lower"]
    assert sorted(parts, key=prompt.index) == parts


def test_an_answer_continues_the_work_that_was_already_done(world: World) -> None:
    def half(project_dir: Path, prompt: str) -> dict[str, Any]:
        append_line(project_dir, prompt)
        return {"status": "blocked", "summary": "Half done.", "question": "And then?"}

    def rest(project_dir: Path, _prompt: str) -> dict[str, Any]:
        assert (project_dir / "app.txt").read_text(encoding="utf-8") == "one\ntwo\n"
        return {"status": "ready", "summary": "Finished.", "question": ""}

    world.tracker.add("ZED-7")
    world.turns["workbench"] = [half, rest]
    runner = world.runner()
    assert runner.watch_once()["sample"]["status"] == "parked"
    world.tracker.say("ZED-7", OWNER, "That is all")
    assert runner.watch_once()["sample"]["status"] == "published"
    assert "This folder is as your earlier attempt left it" in world.prompts[1][1]
    assert "Fix this first" not in world.prompts[1][1]


def test_an_answer_after_the_base_moved_names_the_saved_attempt(world: World) -> None:
    world.tracker.add("ZED-7")
    offline = AgentRunResult(1, error="connection refused")
    world.turns["auditor"] = [lambda _dir, _prompt: offline] * 2
    runner = world.runner()
    assert runner.watch_once()["sample"]["status"] == "parked"
    git(world.root, "commit", "-q", "--allow-empty", "-m", "The base moved on")
    git(world.root, "push", "-q")
    world.tracker.say("ZED-7", OWNER, "It is back")
    assert runner.watch_once()["sample"]["status"] == "published"
    prompt = world.prompts[-2][1]
    (saved,) = git(world.root, "for-each-ref", "--format=%(refname)", "refs/stackos").split()
    assert saved in prompt and "earlier attempt left it" not in prompt
    assert git(world.root, "show", f"{saved}:app.txt") == "one\ntwo"


def test_an_issue_queued_again_goes_back_to_the_queue_when_no_builder_starts(world: World) -> None:
    world.tracker.add("ZED-7")
    world.turns["workbench"] = [_write(".stackos/settings.json", "{}")]
    runner = world.runner()
    assert runner.watch_once()["sample"]["status"] == "parked"
    (world.root / ".stackos/settings.json").unlink(missing_ok=True)
    world.tracker.say("ZED-7", OWNER, "I looked, go on")
    world.tracker.ticket("ZED-7")["stage"] = "Todo"
    stuck = AgentRunResult(None, error="not signed in")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", lambda *_args, **_options: stuck)
        assert "not signed in" in runner.watch_once()["sample"]["detail"]
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert runner.watch_once()["sample"]["status"] == "published"


def test_a_missing_label_does_not_hide_the_question(world: World) -> None:
    world.tracker.labels.remove("needs-owner")
    assert "needs-owner" in _failures(world.runner().preflight("sample"))["tracker ticketry"]
    runner = _parked(world)
    assert len(world.tracker.cards("ZED-7", "Decision Card")) == 1
    world.tracker.say("ZED-7", OWNER, "Go on")
    assert runner.watch_once()["sample"]["status"] == "published"


def test_one_unusable_issue_does_not_hold_up_the_others(world: World) -> None:
    runner = _parked(world)
    del world.tracker.tickets["t-ZED-7"]
    world.tracker.add("ZED-8")
    git(world.root, "push", "-q", "origin", "trunk:refs/heads/stackos/ZED-8")
    world.tracker.add("ZED-9")
    tick = runner.watch_once()["sample"]
    assert tick["delivery"]["issue"] == "ZED-9"
    assert "already published" in tick["parked_needs_attention"]["ZED-8"]
    assert "ZED-7" in tick["parked_needs_attention"]
    assert world.tracker.ticket("ZED-8")["stage"] == "Todo"


def test_a_builder_that_never_starts_leaves_a_fresh_issue_queued(world: World) -> None:
    world.tracker.add("ZED-7")
    stuck = AgentRunResult(None, error="not signed in")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", lambda *_args, **_options: stuck)
        assert "not signed in" in world.runner().watch_once()["sample"]["detail"]
    assert world.tracker.ticket("ZED-7")["stage"] == "Todo"
    assert world.runner().watch_once()["sample"]["status"] == "published"


def test_a_published_change_reaches_its_issue_once_the_tracker_is_back(world: World) -> None:
    create = [sys.executable, "-c", "print('https://forge.example/1')"]
    world.extend(draft_pr_commands={"": {"create": create}})
    world.tracker.add("ZED-7")
    runner = world.runner()
    for number, broken in enumerate(("do_write", "do_write", "do_shift")):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(world.tracker, broken, lambda ticket, **_: {"done": False})
            if broken == "do_shift":
                # The first pass needs a working move to claim the issue, later ones do not.
                assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"
            tick = runner.watch_once()["sample"]
        # Only the first pass delivers. Later ones keep trying without holding up the queue.
        assert tick["status"] == ("idle" if number else "published")
        shown = tick["parked_needs_attention"]["ZED-7"] if number else tick["delivery"]["warning"]
        assert "not on the issue" in shown

    result = runner.watch_once()["sample"]["delivery"]
    assert "warning" not in result and world.published("ZED-7") == result["commit"]
    assert world.tracker.ticket("ZED-7")["stage"] == "In Review"
    (note,) = world.tracker.cards("ZED-7", "Delivery Note")
    assert "https://forge.example/1" in note and "not confirmed" not in note
    assert len(world.launches) == 2, "nothing is built or reviewed again"
    assert runner.watch_once()["sample"]["status"] == "idle"


@pytest.mark.parametrize("branch_kept", [True, False])
def test_a_run_stopped_right_after_its_push_is_finished_when_queued_again(
    world: World, branch_kept: bool
) -> None:
    world.tracker.add("ZED-7")
    publish = headless.jails.Jail.publish

    def stop(jail: Any, remote: str, commit: str) -> None:
        publish(jail, remote, commit)
        raise KeyboardInterrupt("SIGTERM")

    runner = world.runner()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.jails.Jail, "publish", stop)
        with pytest.raises(KeyboardInterrupt):
            runner.watch_once()
    assert runner.watch_once()["sample"]["status"] == "blocked"
    first = world.published("ZED-7")
    if not branch_kept:
        git(world.remote, "update-ref", "-d", "refs/heads/stackos/ZED-7")
    world.tracker.ticket("ZED-7")["stage"] = "Todo"
    result = runner.watch_once()["sample"]["delivery"]
    assert result["outcome"] == "published" and world.published("ZED-7") == result["commit"]
    assert (len(world.launches), result["commit"] == first) == (
        (2, True) if branch_kept else (4, False)
    )
    assert world.tracker.ticket("ZED-7")["stage"] == "In Review"


def test_an_interrupted_run_is_shown_and_not_started_again(world: World) -> None:
    world.tracker.add("ZED-7")

    def stop(_dir: Path, _prompt: str) -> dict[str, Any]:
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)
        return {}

    world.turns["workbench"] = [stop]
    runner = world.runner()
    with pytest.raises(KeyboardInterrupt):
        runner.watch_once()
    tick = runner.watch_once()["sample"]
    assert tick["status"] == "blocked"
    assert "last run did not finish" in tick["parked_needs_attention"]["ZED-7"]
    invoked = CliRunner().invoke(cli, ["headless", "watch", "--once"])
    assert invoked.exit_code == 1, "a blocked project is not a successful pass"
    # Queueing it again is how a person says that they have looked.
    world.tracker.ticket("ZED-7")["stage"] = "Todo"
    assert runner.watch_once()["sample"]["status"] == "published"


# ---- recovery --------------------------------------------------------------------


def _drop(world: World, *names: str) -> pytest.MonkeyPatch:
    """Let these tracker writes go unconfirmed until the patch is undone."""
    patch = pytest.MonkeyPatch()
    for name in names:
        patch.setattr(world.tracker, name, lambda ticket, **_: {"done": False})
    return patch


def _published_but_not_shown(world: World) -> headless.Runner:
    world.tracker.add("ZED-7")
    runner, patch = world.runner(), _drop(world, "do_write")
    assert "not on the issue" in runner.watch_once()["sample"]["delivery"]["warning"]
    patch.undo()
    return runner


def test_a_push_whose_answer_was_lost_is_finished_without_a_person(world: World) -> None:
    world.tracker.add("ZED-7")
    real, down = headless.jails.git, []

    def flaky(cwd: Path, *args: str, **options: Any) -> str:
        if args[0] == "push":
            real(cwd, *args, **options)
            down.append(True)
        if down and args[0] in {"push", "ls-remote"}:
            raise headless.GitError(f"git {args[0]} failed: network is unreachable")
        return real(cwd, *args, **options)

    runner = world.runner()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.jails, "git", flaky)
        assert runner.watch_once()["sample"]["status"] == "parked"
    result = runner.watch_once()["sample"]["delivery"]
    assert (result["outcome"], result["commit"]) == ("published", world.published("ZED-7"))
    assert world.tracker.ticket("ZED-7")["stage"] == "In Review" and len(world.launches) == 2


def test_a_refused_push_waits_for_an_answer_and_then_builds_one_issue(world: World) -> None:
    hook = world.remote / "hooks/pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    world.tracker.add("ZED-7")
    runner = world.runner()
    assert runner.watch_once()["sample"]["status"] == "parked"
    hook.unlink()
    world.tracker.add("ZED-8")
    world.turns["workbench"] = [_blocked("What now?")]
    world.tracker.say("ZED-7", OWNER, "Go on")
    launched = len(world.launches)
    tick = runner.watch_once()["sample"]
    assert (tick["status"], tick["delivery"]["issue"]) == ("parked", "ZED-7")
    assert len(world.launches) == launched + 1


@pytest.mark.parametrize("how", ["merged", "extended"])
def test_a_branch_that_changed_before_its_note_stays_visible(world: World, how: str) -> None:
    runner = _published_but_not_shown(world)
    commit, branch = world.published("ZED-7"), "refs/heads/stackos/ZED-7"
    if how == "merged":
        git(world.remote, "update-ref", "refs/heads/trunk", commit)
        git(world.remote, "update-ref", "-d", branch)
    else:
        extra = git(world.root, "commit-tree", f"{commit}^{{tree}}", "-p", commit, "-m", "Tidy")
        git(world.root, "push", "-q", "origin", f"{extra}:{branch}")
    world.tracker.add("ZED-8")
    tick = runner.watch_once()["sample"]
    assert "not on the issue" in tick["parked_needs_attention"]["ZED-7"]
    assert tick["delivery"]["issue"] == "ZED-8", "it does not hold up the next issue"


def test_a_hand_off_that_keeps_failing_does_not_hold_up_the_queue(world: World) -> None:
    runner = _published_but_not_shown(world)
    world.tracker.add("ZED-8")
    patch = pytest.MonkeyPatch()
    write = world.tracker.do_write

    def refuse(ticket: str, **options: Any) -> Any:
        return {"done": False} if ticket == "t-ZED-7" else write(ticket, **options)

    patch.setattr(world.tracker, "do_write", refuse)
    tick = runner.watch_once()["sample"]
    patch.undo()
    assert (tick["status"], tick["delivery"]["issue"]) == ("published", "ZED-8")
    assert "not on the issue" in tick["parked_needs_attention"]["ZED-7"]


def test_a_renamed_issue_still_gets_its_delivery_note(world: World) -> None:
    runner = _published_but_not_shown(world)
    world.tracker.ticket("ZED-7")["code"] = "NEW-1"
    result = runner.watch_once()["sample"]["delivery"]
    assert (result["outcome"], result["branch"]) == ("published", "stackos/ZED-7")
    assert "warning" not in result and len(world.launches) == 2


def test_a_person_who_moves_the_issue_during_a_run_has_the_last_word(world: World) -> None:
    world.tracker.states.append("Canceled")
    world.tracker.add("ZED-7")

    def cancel(folder: Path, prompt: str) -> dict[str, Any]:
        world.tracker.ticket("ZED-7")["stage"] = "Canceled"
        return approve(folder, prompt)

    world.turns["auditor"] = [cancel]
    assert world.runner().watch_once()["sample"]["status"] == "published"
    assert world.tracker.ticket("ZED-7")["stage"] == "Canceled"
    assert len(world.tracker.cards("ZED-7", "Delivery Note")) == 1

    world.tracker.add("ZED-8")

    def fails(*_args: Any, **_options: Any) -> AgentRunResult:
        world.tracker.ticket("ZED-8")["stage"] = "Canceled"
        return AgentRunResult(None, error="not signed in")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", fails)
        assert "not signed in" in world.runner().watch_once()["sample"]["detail"]
    assert world.tracker.ticket("ZED-8")["stage"] == "Canceled"


@pytest.mark.parametrize("stopped", [False, True])
def test_tampering_is_named_even_when_the_stage_ends_badly(world: World, stopped: bool) -> None:
    def tamper(folder: Path, prompt: str) -> dict[str, Any]:
        with (world.root / ".git/info/exclude").open("a", encoding="utf-8") as stream:
            stream.write("helper.txt\n")
        if stopped:
            raise KeyboardInterrupt("SIGTERM")
        raise OSError("Directory not empty")

    world.tracker.add("ZED-7")
    world.turns["workbench"] = [tamper]
    runner = world.runner()
    if stopped:
        with pytest.raises(KeyboardInterrupt):
            runner.watch_once()
    else:
        assert runner.watch_once()["sample"]["status"] == "parked"
    world.tracker.say("ZED-7", OWNER, "Yes, retry")
    tick = runner.watch_once()["sample"]
    assert tick["status"] == "blocked", "an answer cannot make the change trusted"
    assert "info/exclude" in tick["parked_needs_attention"]["ZED-7"]

    # A person looked and queued it again. From then on it recovers like any other issue.
    world.tracker.ticket("ZED-7")["stage"] = "Todo"
    patch = _drop(world, "do_write")
    assert "not on the issue" in runner.watch_once()["sample"]["delivery"]["warning"]
    patch.undo()
    assert "warning" not in runner.watch_once()["sample"]["delivery"]


def test_a_stopped_run_stays_visible_when_the_next_builder_cannot_start(world: World) -> None:
    def stop(_dir: Path, _prompt: str) -> dict[str, Any]:
        raise KeyboardInterrupt("SIGTERM")

    world.tracker.add("ZED-7")
    world.turns["workbench"] = [stop]
    runner = world.runner()
    with pytest.raises(KeyboardInterrupt):
        runner.watch_once()
    stuck = AgentRunResult(None, error="not signed in")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", lambda *_args, **_options: stuck)
        with pytest.raises(headless.ActionRequired):
            runner.deliver("ZED-7", "sample")
    assert runner.watch_once()["sample"]["status"] == "blocked"


@pytest.mark.parametrize("trouble", ["stopped", "unreadable"])
def test_a_note_never_claims_to_know_about_an_unconfirmed_draft(world: World, trouble: str) -> None:
    script = "import sys; sys.stdout.buffer.write(b'https://forge.example/1 \\xff')"
    if trouble == "stopped":
        script = "print('https://forge.example/1')"
    world.extend(draft_pr_commands={"": {"create": [sys.executable, "-c", script]}})
    world.tracker.add("ZED-7")
    runner, run = world.runner(), headless.configured_command

    def stop(*args: Any, **values: str) -> str:
        run(*args, **values)
        raise KeyboardInterrupt("SIGTERM")

    if trouble == "stopped":
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(headless, "configured_command", stop)
            with pytest.raises(KeyboardInterrupt):
                runner.watch_once()
        world.tracker.ticket("ZED-7")["stage"] = "Todo"
    assert runner.watch_once()["sample"]["status"] == "published"
    (note,) = world.tracker.cards("ZED-7", "Delivery Note")
    assert "The draft pull request is not confirmed" in note


def test_a_lease_lost_during_a_launch_fails_only_that_pass(world: World) -> None:
    world.tracker.add("ZED-7")
    control = SliceLease.control

    def lost(self: SliceLease, guard: Any) -> Any:
        self._lost = "Another run took over this repository"
        return control(self, guard)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(SliceLease, "control", lost)
        assert world.runner().watch_once()["sample"]["status"] == "failed"


@pytest.mark.parametrize(
    "url, place",
    [
        ("git@h.example:42/repo.git", ("h.example", "42/repo")),
        ("ssh://git@h.example:42/o/repo.git", ("h.example:42", "o/repo")),
        ("ssh://git@h.example:22/o/repo.git", ("h.example", "o/repo")),
        ("https://h.example:443/o/repo.git", ("h.example", "o/repo")),
        ("https://h.example:22/o/repo.git", ("h.example:22", "o/repo")),
        ("ssh://git@h.example:/o/repo.git", ("h.example", "o/repo")),
        ("https://user@H.example/o/repo/", ("h.example", "o/repo")),
        ("h.example:o/repo", ("h.example", "o/repo")),
        ("/srv/git/repo.git", ("", "srv/git/repo")),
    ],
)
def test_a_remote_url_names_its_host_and_repository(url: str, place: tuple[str, str]) -> None:
    assert headless.remote_identity(url) == place


def test_a_stop_request_is_never_swallowed_when_worktree_or_lease_is_gone(world: World) -> None:
    def vanish_and_stop(folder: Path, _prompt: str) -> dict[str, Any]:
        shutil.rmtree(folder)
        (world.settings.state_dir / "headless" / "slice_leases.json").write_text("{}", "utf-8")
        raise KeyboardInterrupt("SIGTERM")

    world.tracker.add("ZED-7")
    world.turns["workbench"] = [vanish_and_stop]
    with pytest.raises(KeyboardInterrupt):
        world.runner().watch_once()


def test_prelaunch_tracker_hiccup_still_releases_claim_and_late_handoff_tidies_up(
    world: World,
) -> None:
    runner = _parked(world)
    assert "needs-owner" in world.tracker.ticket("ZED-7")["tags"]
    world.tracker.say("ZED-7", OWNER, "Ship it")

    create, get, down = headless.jails.Jail.create, world.tracker.do_get, {"on": False}

    def trip_after_create(self: Any, resume: bool = False) -> str | None:
        saved = create(self, resume)
        down["on"] = True
        return saved

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.jails.Jail, "create", trip_after_create)
        patch.setattr(
            world.tracker, "do_get", lambda ticket: {"ticket": {}} if down["on"] else get(ticket)
        )
        first_tick = runner.watch_once()["sample"]
        assert first_tick["status"] == "failed", first_tick

    # Once the tracker answers again, the project is not stuck in `blocked`; late handoff
    # clears `needs-owner` and still posts the Delivery Note even if a person moved the issue.
    down["on"] = False
    drop = _drop(world, "do_write")
    assert "not on the issue" in runner.watch_once()["sample"]["delivery"]["warning"]
    drop.undo()
    world.tracker.states.append("Canceled")
    world.tracker.ticket("ZED-7")["stage"] = "Canceled"
    assert runner.watch_once()["sample"]["status"] == "published"
    assert world.tracker.ticket("ZED-7")["stage"] == "Canceled"
    assert "needs-owner" not in world.tracker.ticket("ZED-7")["tags"]
    assert len(world.tracker.cards("ZED-7", "Delivery Note")) == 1


def test_float_inputs_bad_extension_types_commit_ids_and_stray_plugins_behave(
    world: World, tmp_path: Path
) -> None:
    world.extend(max_iterations=2.5)
    report = world.runner().preflight("sample", offline=True)
    assert not report["ok"] and "not of type 'integer'" in _failures(report)["workflow"]

    world.extend(max_iterations=2.0)
    role_text = (
        "Build it.\nSource preset: stackos.sdlc.delivery v0.7.35\n"
        f"Every digest must cite its commit, e.g. {'c0ffee12' * 5}."
    )
    world.assign(
        delivery_agent={
            "name": "b",
            "instructions": role_text,
            "host_key": "workbench",
            "model": "wb-large-7",
        }
    )
    ok_report = world.runner().preflight("sample", offline=True)
    assert ok_report["ok"], _failures(ok_report)
    world.tracker.add("ZED-7")
    assert world.runner().watch_once()["sample"]["status"] == "published"

    headless.repository_contract.cache_clear()
    (tmp_path / "plugins").mkdir()
    bundled = Path(headless.__file__).parents[2] / "plugins"
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(headless.templates, "_clone_plugins_root", lambda: tmp_path / "plugins")
            patch.setattr(headless.templates, "_bundled_plugins_root", lambda: bundled)
            assert hasattr(headless.repository_contract(), "load_repo_specs")
    finally:
        headless.repository_contract.cache_clear()

    from stackos.workflows.template_loader import WorkflowTemplateLoader

    with world.session() as session:
        spec = (
            WorkflowTemplateLoader(session, sync_plugins=False)
            .describe_template(key=headless.WORKFLOW, project_id=world.project_id)
            .spec
        )
    inputs = [item.model_dump(mode="json") for item in spec.inputs]
    for item in inputs:
        if item["key"] == "queue_label":
            item["type"] = "text"
    contracts = [item.model_dump(mode="json") for item in spec.action_contracts]
    world.call(
        "workflowExtension.upsert",
        {
            "project_id": world.project_id,
            "workflow_key": headless.WORKFLOW,
            "enabled": True,
            "input_defaults_json": {"owner_principal_refs": [OWNER]},
            "template_overrides_json": {"action_contracts": contracts, "inputs": inputs},
        },
    )
    bad = world.runner().preflight("sample", offline=True)
    assert not bad["ok"] and "'text'" in _failures(bad)["workflow"]


# ---- what a person decided, and what stays on this machine ------------------------


def _during_setup(world: World, act: Callable[[], None]) -> pytest.MonkeyPatch:
    """Let something happen while the worktree is being prepared."""
    patch, create = pytest.MonkeyPatch(), headless.jails.Jail.create

    def prepared(self: Any, resume: bool = False) -> str | None:
        act()
        return create(self, resume)

    patch.setattr(headless.jails.Jail, "create", prepared)
    return patch


@pytest.mark.parametrize("how", ["canceled", "claimed by a person", "label removed"])
def test_an_issue_taken_back_during_setup_is_left_alone(world: World, how: str) -> None:
    world.tracker.states.append("Canceled")
    world.tracker.add("ZED-7")
    ticket = world.tracker.ticket("ZED-7")

    def take_back() -> None:
        if how == "label removed":
            ticket["tags"].remove("stackos")
        else:
            ticket["stage"] = "Canceled" if how == "canceled" else "In Progress"

    patch = _during_setup(world, take_back)
    tick = world.runner().watch_once()["sample"]
    left = dict(ticket)
    patch.undo()
    assert (tick["status"], world.launches, world.tracker.notes) == ("idle", [], [])
    expected = {"canceled": "Canceled", "label removed": "Todo"}.get(how, "In Progress")
    assert left["stage"] == expected and world.published("ZED-7") is None
    assert world.runner().watch_once()["sample"]["parked_needs_attention"] == {}


def test_a_failed_setup_never_undoes_a_persons_own_claim(world: World) -> None:
    world.tracker.add("ZED-7")

    def fails(_self: Any, _remote: str) -> None:
        world.tracker.ticket("ZED-7")["stage"] = "In Progress"
        raise headless.GitError("git ls-remote failed: network is unreachable")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.jails.Jail, "published", fails)
        assert world.runner().watch_once()["sample"]["status"] == "failed"
    assert world.tracker.ticket("ZED-7")["stage"] == "In Progress"


def _cannot_start(world: World, runner: Any, *, outage: bool) -> None:
    """Run one pass in which the app cannot start and the tracker may stop answering as well."""
    down = pytest.MonkeyPatch()

    def cannot_start(*_args: Any, **_options: Any) -> AgentRunResult:
        for name in ("do_get", "do_board", "do_shift") if outage else ():
            down.setattr(world.tracker, name, lambda **_: {})
        return AgentRunResult(None, error="not signed in")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.hosts, "run_agent", cannot_start)
        tick = runner.watch_once()["sample"]
    assert tick["status"] == "failed" and "not signed in" in tick["detail"], tick
    if outage:
        assert "ZED-7" in str(runner.watch_once()["sample"]), "an outage hides nothing"
    down.undo()


@pytest.mark.parametrize("asked_before", [False, True])
def test_an_issue_left_behind_by_an_outage_is_shown_until_a_person_acts(
    world: World, asked_before: bool
) -> None:
    runner, ticket = world.runner(), lambda: world.tracker.ticket("ZED-7")
    if asked_before:
        _parked(world)
        world.tracker.say("ZED-7", OWNER, "The second")
        assert runner.watch_once()["sample"]["status"] == "published"
        ticket().update(stage="Todo")
        git(world.root, "push", "-q", "origin", ":refs/heads/stackos/ZED-7")
    else:
        world.tracker.add("ZED-7")
    launches = len(world.launches)
    _cannot_start(world, runner, outage=False)
    assert ticket()["stage"] == "Todo", "it is given back"
    _cannot_start(world, runner, outage=True)
    assert ticket()["stage"] == "In Progress"

    world.tracker.say("ZED-7", OWNER, "I am doing this one myself")
    for _ in range(2):
        tick = runner.watch_once()["sample"]
        assert tick["status"] == "idle" and "ZED-7" in tick["parked_needs_attention"]
    assert len(world.launches) == launches, "nobody approved it again"
    ticket()["stage"] = "Done"
    assert runner.watch_once()["sample"]["parked_needs_attention"] == {}
    ticket()["stage"] = "Todo"
    assert runner.watch_once()["sample"]["status"] == "published"


@pytest.mark.parametrize("queued_again", [False, True])
def test_an_answer_still_resumes_the_work_after_an_outage(world: World, queued_again: bool) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", OWNER, "The second")
    if queued_again:
        world.tracker.ticket("ZED-7")["stage"] = "Todo"
    _cannot_start(world, runner, outage=True)
    _cannot_start(world, runner, outage=False)
    assert runner.watch_once()["sample"]["status"] == "published"
    assert "The second" in world.prompts[-2][1]


def test_an_issue_canceled_right_before_the_claim_is_not_built(world: World) -> None:
    world.tracker.states.append("Canceled")
    world.tracker.add("ZED-7")
    move = headless.trackers.Tracker.move

    def too_late(self: Any, issue: Any, state: str, *expected: str) -> bool:
        if state == "In Progress":
            world.tracker.ticket("ZED-7")["stage"] = "Canceled"
        return move(self, issue, state, *expected)

    world.patch.setattr(headless.trackers.Tracker, "move", too_late)
    assert world.runner().watch_once()["sample"]["status"] == "idle"
    assert world.launches == [] and world.tracker.ticket("ZED-7")["stage"] == "Canceled"


def test_an_unreadable_issue_does_not_hold_up_the_next_one(world: World) -> None:
    world.tracker.add("ZED-7")
    world.tracker.add("ZED-8")
    notes = world.tracker.do_notes
    unreadable = lambda ticket, **page: {} if ticket == "t-ZED-7" else notes(ticket, **page)  # noqa: E731
    world.patch.setattr(world.tracker, "do_notes", unreadable)
    tick = world.runner().watch_once()["sample"]
    assert tick["delivery"]["issue"] == "ZED-8" and "ZED-7" in tick["parked_needs_attention"]


@pytest.mark.parametrize("asked", [True, False])
def test_a_refused_push_needs_attention_only_without_a_visible_question(
    world: World, asked: bool
) -> None:
    world.tracker.add("ZED-7")
    hook = world.remote / "hooks/pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    runner, silent = world.runner(), pytest.MonkeyPatch() if asked else _drop(world, "do_write")
    assert runner.watch_once()["sample"]["status"] == "parked"
    silent.undo()
    tick = runner.watch_once()["sample"]
    assert (tick["status"], [*tick["parked_needs_attention"]]) == (
        "idle",
        [] if asked else ["ZED-7"],
    )
    hook.unlink()
    if asked:
        world.tracker.say("ZED-7", OWNER, "Try again")
    else:
        world.tracker.ticket("ZED-7")["stage"] = "Todo"
    assert runner.watch_once()["sample"]["status"] == "published"


def test_every_owner_decision_reaches_the_builder_and_the_reviewer(world: World) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", OWNER, "Keep the header. " + "Background. " * 2_500)
    world.tracker.say("ZED-7", OWNER, "Add the second line")
    assert runner.watch_once()["sample"]["status"] == "published"
    for host, prompt in world.prompts[1:]:
        assert "Keep the header." in prompt and "Add the second line" in prompt, host


def test_a_conversation_too_long_to_hand_over_is_refused_and_not_used_up(world: World) -> None:
    runner = _parked(world)
    world.tracker.say("ZED-7", OWNER, "Keep the header. " + "Background. " * 10_000)
    world.tracker.add("ZED-8")
    tick = runner.watch_once()["sample"]
    assert "too long" in tick["parked_needs_attention"]["ZED-7"]
    assert tick["delivery"]["issue"] == "ZED-8", "it does not hold up the next issue"
    (row,) = (r for r in _cursor(world).rows().values() if r["key"] == "ZED-7")
    assert row["consumed_comment_ids"] == []
    with pytest.raises(headless.JailViolation, match="too long"):
        runner.deliver("ZED-7", "sample", dry_run=True)


def _cursor(world: World) -> Any:
    return headless.trackers.ReplyCursor(world.settings.state_dir, world.project_id)


def _unreadable(name: str) -> Callable[[Path, str], dict[str, Any]]:
    def turn(project_dir: Path, _prompt: str) -> dict[str, Any]:
        (project_dir / name).write_text("x\n", encoding="utf-8")
        (project_dir / name).chmod(0)
        return {"status": "ready", "summary": "Done.", "question": ""}

    return turn


@pytest.mark.parametrize(
    "source", ["builder", "reviewer", "git", "proof", "push", "draft", "no draft", "one of three"]
)
def test_command_output_stays_on_this_machine(world: World, source: str) -> None:
    output = "LOCAL-OUTPUT row 17 of customers.csv"
    events = json.dumps({"item": {"type": "command_execution", "aggregated_output": output}})
    failed = AgentRunResult(1, error=f"{events}\nNo result", raw_text=f"{events}\n")
    world.tracker.add("ZED-7")
    if source == "builder":
        world.turns["workbench"] = [lambda _dir, _prompt: failed]
    elif source == "reviewer":
        world.turns["auditor"] = [lambda _dir, _prompt: failed] * 2
    elif source == "git":
        world.extend(max_iterations=1)
        world.turns["workbench"] = [_unreadable(f"{output}.txt")]
    elif source == "one of three":
        more = {"name": "r", "instructions": "Judge.", "host_key": "auditor", "model": "aud-fine-2"}
        world.assign(review_agent_b=more, review_agent_c=more)
        world.turns["auditor"] = [approve, approve, *[lambda _dir, _prompt: failed] * 2]
    elif source == "proof":
        world.extend(max_iterations=1)
        spelled = f"print('LOCAL-' + '{output.removeprefix('LOCAL-')}'); exit(1)"
        world.list_repository(gateCommand=[sys.executable, "-c", spelled])
    elif source == "push":
        hook = world.remote / "hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho '{output}' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
    else:
        address = 'https://h.example/1",' if source == "draft" else ""
        create = [sys.executable, "-c", f"print('{address}{output}')"]
        world.extend(draft_pr_commands={"": {"create": create}})

    result = world.runner().deliver("ZED-7", "sample")

    published = source in {"draft", "no draft", "one of three"}
    assert result["outcome"] == ("published" if published else "parked"), result
    (posted,) = [n["text"] for n in world.tracker.notes]
    assert "LOCAL-OUTPUT" not in posted
    assert str(world.root) not in posted and sys.executable not in posted
    records = [
        p.read_text(encoding="utf-8") for p in (world.root / ".stackos/runs").rglob("*.json")
    ]
    if source in {"builder", "reviewer", "one of three"}:
        assert not any("LOCAL-OUTPUT" in text for text in records), "it is a copy of raw output"
        assert any("No result" in text for text in records), "the operator can look it up"
    elif source in {"proof", "push"}:
        assert any("LOCAL-OUTPUT" in text for text in records), "the operator can look it up"
    if not published:
        assert ".stackos/runs/ZED-7/" in posted, "the card says where to look"


# ---- readiness means that work can start ------------------------------------------


def _push_from_elsewhere(world: World, change: Callable[[Path], None]) -> None:
    other = world.root.parent / f"clone-{len(list(world.root.parent.iterdir()))}"
    git(world.root.parent, "clone", "-q", str(world.remote), str(other))
    change(other)
    git(other, "add", "-A")
    who = ("-c", "user.name=x", "-c", "user.email=x@example.invalid")
    git(other, *who, "commit", "-qm", "Change the base")
    git(other, "push", "-q")


def test_readiness_follows_the_remote_and_not_the_last_fetch(world: World) -> None:
    makefile = "check:\n\tpython3 proof.py\n"
    world.list_repository()
    world.tracker.add("ZED-7")
    assert world.runner().watch_once()["sample"]["status"] == "ACTION_REQUIRED"

    _push_from_elsewhere(world, lambda other: (other / "Makefile").write_text(makefile) and None)
    offline = world.runner().preflight("sample", offline=True)
    assert "declares no proof" in _failures(offline)["gate"], "offline knows only the last fetch"
    assert world.runner().preflight("sample")["ok"]

    _push_from_elsewhere(world, lambda other: (other / "Makefile").unlink())
    assert "declares no proof" in _failures(world.runner().preflight("sample"))["gate"]
    _push_from_elsewhere(world, lambda other: (other / "Makefile").write_text(makefile) and None)
    assert world.runner().watch_once()["sample"]["status"] == "published"


def test_a_machine_that_cannot_take_a_lease_is_not_ready(world: World) -> None:
    def unavailable() -> str:
        raise SliceLeaseError("This machine's boot identity is unavailable")

    assert world.runner().preflight("sample")["ok"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(headless.leases, "host_id", unavailable)
        report = world.runner().preflight("sample", offline=True)
    assert (report["ok"], report["status"]) == (False, "ACTION_REQUIRED")
    assert "boot identity" in report["local_runtime"]["leases"]["detail"]
    assert json.loads(world.runner().leases.store.path.read_text(encoding="utf-8")) == {}


def test_offline_preflight_never_asks_an_app_for_its_models(world: World) -> None:
    asked: list[str] = []

    def listing(cli: str) -> tuple[str, ...]:
        asked.append(cli)
        return ("aud-fine-2",)

    definitions = hosts._definitions()

    def with_live_list() -> tuple[hosts.HostMcpDefinition, ...]:
        live = {"native_models": listing, "cli": lambda _root: sys.executable}
        return tuple(
            replace(d, **live) if d.policy.host_key == "auditor" else d for d in definitions
        )

    world.patch.setattr(hosts, "_definitions", with_live_list)
    newer = {"name": "r", "instructions": "Judge.", "host_key": "auditor", "model": "aud-next-3"}
    world.assign(review_agent=newer)
    report = world.runner().preflight("sample", offline=True)
    assert report["ok"], _failures(report)
    assert asked == []
    external = report["projects"]["sample"]["external"]
    assert external["models review_agent"]["status"] == "skipped_offline"
    assert "aud-next-3" in _failures(world.runner().preflight("sample"))["roles"]
    assert asked, "only the live list can refuse it"


@pytest.mark.parametrize("trouble", ["no owners", "no card", "tampering", ""])
def test_a_pass_that_leaves_an_unanswerable_issue_is_not_a_success(
    world: World, trouble: str
) -> None:
    world.tracker.add("ZED-7")
    world.turns["workbench"] = [_blocked("Which line should I add?")]
    if trouble == "no owners":
        world.extend(owner_principal_refs=[])
    elif trouble == "no card":
        world.patch.setattr(world.tracker, "do_write", lambda ticket, **_: {"done": False})
    elif trouble == "tampering":
        world.turns["workbench"] = [_write(".stackos/settings.json", "{}")]
    world.patch.setattr(headless, "Runner", world.runner)
    for number in range(2):
        invoked = CliRunner().invoke(cli, ["headless", "watch", "--once"])
        tick = json.loads(invoked.stdout)["sample"]
        assert tick["status"] == (
            "parked" if not number else "blocked" if trouble == "tampering" else "idle"
        )
        assert ("ZED-7" in tick["parked_needs_attention"]) is bool(trouble), number
        assert invoked.exit_code == int(bool(trouble)), number


def test_a_port_tells_remotes_apart_but_is_no_part_of_the_host_settings(world: World) -> None:
    url = "ssh://git@h.example:42/o/repo.git"
    git(world.root, "remote", "set-url", "origin", url)
    world.extend(draft_pr_commands={"h.example": {"create": [sys.executable, "{repo}"]}})
    world.bind(git_remote_url=url.replace("42", "43"))
    report = world.runner().preflight("sample", offline=True)
    assert "recorded remote" in _failures(report)["repository"]
    world.bind(git_remote_url=url, repo_fingerprint="path:again")
    runner = world.runner()
    with runner.session() as session:
        (target,), _ = runner.targets(session, "sample")
        plan, checks = runner.plan(session, target, False)
    assert plan is not None, checks
    assert plan.forge == ("h.example", "o/repo")
    assert plan.draft_commands == {"create": [sys.executable, "{repo}"]}
