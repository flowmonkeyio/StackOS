"""Run the CLI through isolated daemon operations without a live account or host."""

import json
import subprocess
import sys
from io import StringIO
from threading import Event

import pytest
from apscheduler.events import EVENT_JOB_EXECUTED
from typer.testing import CliRunner

from plugins.engineering.scripts import bounded_slice
from stackos import task_delivery
from stackos.cli import app, operation_commands
from stackos.host_mcp.result import AgentRunResult
from tests.helpers.native_task_routes import native_route_defaults  # noqa: F401
from tests.integration.test_mcp.conftest import MCPClient
from tests.integration.test_mcp.test_mcp_linear_actions import _seed_linear_credential
from tests.integration.test_repositories.test_task_delivery import (
    commit,
    generic_result,
    git,
    native_source_fixtures,  # noqa: F401
)

WORKFLOW = "engineering.bounded-slice"


@pytest.mark.parametrize("scenario", ["blocked-build", "review-repair", "before-marker"])
def test_run_workflow(client, auth_token, tmp_path, monkeypatch, settings, httpx_mock, scenario):
    repair = scenario != "blocked-build"
    interrupted = scenario == "before-marker"
    root = tmp_path / "workspace-demo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.org")
    commit(root, "base")
    repo = tmp_path / "service"
    git(tmp_path, "clone", str(root), str(repo))
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    mapping = tmp_path / "repos.yaml"
    mapping.write_text("service: service\n")
    monkeypatch.setenv("STACKOS_REPOS_FILE", str(mapping))
    logs = root / ".stackos/runs/ENG-123"
    tree = repo / ".worktrees/ENG-123"
    proof = [sys.executable, "-c", "from pathlib import Path; assert Path('fix').is_file()"]
    monkeypatch.chdir(root)
    monkeypatch.setenv("STACKOS_WORKFLOW", WORKFLOW)
    calls = {}
    results = {}

    def request(method, path, *, body, quiet_errors):
        name = path.split("/")[-2]
        assert quiet_errors or name in {"workspace.resolve", "runPlan.get", "tracker.get"}
        calls[name] = body["arguments"]
        response = client.post(
            path,
            json=body,
            headers={
                "Authorization": f"Bearer {auth_token}",
                "X-StackOS-Client-Surface": "cli",
            },
        )
        if response.status_code != 200:
            pytest.fail(f"{name} failed: {response.text[:460]}")
        payload = response.json()
        results[name] = payload
        if name == "runPlan.validate" and not payload.get("valid"):
            pytest.fail(str(payload.get("errors", list(payload)))[:420])
        return payload

    request(
        "POST",
        "/api/v1/operations/workspace.bootstrap/call",
        body={"arguments": {"cwd": str(root)}},
        quiet_errors=True,
    )
    project = results["workspace.bootstrap"]["data"]["project_id"]
    mcp = MCPClient(client, auth_token)
    credential = _seed_linear_credential(settings=settings, project_id=project)
    search = {
        "nodes": [{"id": "issue-1", "identifier": "ENG-123", "title": "Small task"}],
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    for _ in range(2):
        httpx_mock.add_response(
            method="POST",
            url="https://api.linear.app/graphql",
            json={"data": {"searchIssues": search}},
        )
    httpx_mock.add_response(
        method="POST",
        url="https://api.linear.app/graphql",
        json={
            "data": {
                "commentCreate": {
                    "success": True,
                    "comment": {
                        "id": "comment-1",
                        "issue": {"id": "issue-1", "identifier": "ENG-123"},
                    },
                }
            }
        },
    )
    setup = client.post(
        "/api/v1/operations/tracker.configureDelivery/call",
        json={
            "arguments": {
                "project_id": project,
                "delivery": {
                    "delivery_agent": {"name": "builder", "instructions": "Build and publish."},
                    "review_agent": {"name": "reviewer", "instructions": "Review independently."},
                },
            }
        },
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert setup.status_code == 200
    done = Event()
    phases = []

    def seal_reviewed_tree(approved, rejected):
        # Route only CLI transport through the isolated app. Read fresh raw records
        # on every seal, including the controls with corrupt or stale receipts.
        real_run = subprocess.run

        def run(command, **kwargs):
            if command[0] != "stackos":
                return real_run(command, **kwargs)
            reply = CliRunner().invoke(
                app, command[1:], input=kwargs["input"], catch_exceptions=False
            )
            assert reply.exit_code == 0, reply.output
            payload = json.loads(reply.output)
            if command[3] == "runPlan.get" and fault == "mixed-timezones":
                payload["steps"][1]["claimed_at"] = "2026-01-01T12:00:00+02:00"
            if command[3] == "tracker.get":
                tickets = {t["key"].rsplit("-", 1)[-1]: t for t in payload["tickets"]}
                review = tickets["review"]["completion_evidence_json"]["automatic_delivery"]
                if fault == "partial-repair":
                    tickets["review"]["context_json"].pop("review_repair")
                if fault == "different-rejection":
                    tickets["build"]["context_json"]["review_repair"]["tree"] = "0" * 40
                if fault == "missing":
                    review.pop("review")
                if fault == "same-agent":
                    review["review"]["agent"] = review["sessions"]["review"]["agent"] = "builder"
                    review["review"]["launch"]["agent"] = "builder"
                if fault == "same-session":
                    review["review"]["thread_id"] = review["sessions"]["review"]["thread_id"] = (
                        "session-build"
                    )
                if fault == "unaccepted":
                    review["review"]["validated_outcome"] = None
                if fault == "old-claim":
                    review["review"]["launch"]["started_at"] = "2000-01-01T00:00:00+00:00"
                if fault == "mixed-timezones":
                    tickets["review"]["claimed_at"] = "2026-01-01T12:00:00+02:00"
                    review["review"]["launch"]["started_at"] = "2026-01-01T10:00:00"
                if fault == "stale":
                    result = review["review"]["result"]
                    outputs = json.loads(result["outputs"])
                    outputs["assessment"]["tree"] = rejected
                    result["outputs"] = json.dumps(outputs)
            if command[3] == "runPlan.get" and fault == "stale":
                payload["steps"][1]["result_json"]["assessment"]["tree"] = rejected
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(payload))

        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "run", run)
            before = git(tree, "rev-parse", "HEAD")
            if interrupted:
                fault = None
                assert approved == rejected and not (logs / "rejected.json").exists()
                assert bounded_slice.main(["seal", "ENG-123", "--limit", "1"]) == 1
                assert git(tree, "rev-parse", "HEAD") == before
                return
            for fault in (
                "partial-repair",
                "different-rejection",
                "missing",
                "same-agent",
                "same-session",
                "unaccepted",
                "old-claim",
                "stale",
            ):
                assert bounded_slice.main(["seal", "ENG-123", "--limit", "1"]) == 1, fault
                assert git(tree, "rev-parse", "HEAD") == before
            fault = "mixed-timezones"
            assert bounded_slice.main(["seal", "ENG-123", "--limit", "1"]) == 0
            assert git(tree, "rev-parse", "HEAD^{tree}") == approved

    def execute(*args, **kwargs):
        packet = json.loads(args[3])
        phases.append(packet["phase"])
        ticket = packet["brief"]["ticket"]
        key = ticket["key"]
        step = key.rsplit("-", 1)[-1]
        rejected = (
            json.loads((logs / "proof.json").read_text())["tree"]
            if repair and len(phases) > 1
            else None
        )
        plan_id = packet["workflow_step"]["run_plan_id"]
        dependencies = {
            item["step_id"]: item["result_json"]
            for item in packet["workflow_step"]["direct_dependency_handoffs"]
        }
        thread = f"session-{step}"
        status = "success"
        if repair and step != "handoff" and len(phases) > 2:
            assert kwargs["resume_thread_id"] == thread
            assert ticket["context_json"]["review_repair"]["tree"] == rejected
        if step == "build" and len(phases) == 1:
            response = mcp.call_tool_structured(
                "action.execute",
                {
                    "project_id": project,
                    "action_ref": "linear.issues.search",
                    "input_json": {"term": "ENG-123"},
                    "credential_ref": credential,
                    "run_token": results["runPlan.start"]["data"]["run_token"],
                    "response_mode": "raw",
                },
            )
            found = response["data"]["output_json"]["data"]["searchIssues"]["nodes"][0]
            assert found["identifier"] == "ENG-123"
            assert found["issue_ref"].startswith("provider-object:")
            candidate = {
                "issue_ref": found["issue_ref"],
                "status": "blocked",
                "brief": "Small task",
                "evidence": "Failed proof",
            }
            explicit = mcp.call_tool_structured(
                "action.execute",
                {
                    "project_id": project,
                    "action_ref": "linear.issues.search",
                    "input_json": {"term": "Small task"},
                    "credential_ref": credential,
                    "run_token": results["runPlan.start"]["data"]["run_token"],
                    "output_policy_json": {"mode": "always_file"},
                    "response_mode": "raw",
                },
            )
            assert explicit["data"]["output_json"]["output_mode"] == "file"
            if repair:
                issue = {**found, "project": {"name": "service"}}
                with monkeypatch.context() as patch:
                    patch.setattr(sys, "stdin", StringIO(json.dumps(issue)))
                    assert (
                        bounded_slice.main(
                            ["prepare", "ENG-123", "--base", "main", "--run-plan-id", str(plan_id)]
                        )
                        == 0
                    )
                (tree / "fix").write_text("missing warning")
                original = bounded_slice.verify(logs, bounded_slice.load_repos(), 1, proof=proof)
                candidate.update(status="proved", tree=original, evidence="proof.json")
            outputs = {"candidate": candidate}
        elif step == "build" and interrupted:
            # Both tickets survived the interruption before the local repair marker.
            # Even fresh successful reports cannot authorize the original proof.
            outputs = {"candidate": ticket["context_json"]["review_repair"]["candidate"]}
        elif step == "build":
            assert (
                bounded_slice.main(["repair", "ENG-123", "--limit", "1", "--rejected", rejected])
                == 0
            )
            (tree / "fix").write_text("warning restored")
            repaired = bounded_slice.verify(logs, bounded_slice.load_repos(), 1, proof=proof)
            assert repaired != rejected
            candidate = ticket["context_json"]["review_repair"]["candidate"]
            outputs = {
                "candidate": {**candidate, "tree": repaired, "evidence": "proof-repair.json"}
            }
        else:
            candidate = dependencies["build"]["candidate"]
            comment = {
                "project_id": project,
                "action_ref": "linear.comments.create",
                "input_json": {
                    "issue_ref": candidate["issue_ref"],
                    "body": "The change needs owner attention.",
                },
                "credential_ref": credential,
                "run_token": results["runPlan.start"]["data"]["run_token"],
                "output_policy_json": {"mode": "inline"},
                "response_mode": "raw",
            }
            if step == "review":
                denied = mcp.call_tool_error("action.execute", comment)
                assert denied["data"]["tool"] == "action.execute"
                if repair and len(phases) == 2:
                    failure = {
                        "verdict": "BLOCK",
                        "tree": candidate["tree"],
                        "evidence": "lost warning",
                    }
                    outputs = {"assessment": failure}
                    for target in ("build", "review"):
                        mcp.call_tool_structured(
                            "tracker.updateTicket",
                            {
                                "project_id": project,
                                "ticket_key": f"workflow-{plan_id}-{target}",
                                "patch_json": {
                                    "context_json": {
                                        "review_repair": {
                                            **failure,
                                            "candidate": candidate,
                                            "required_fixes": ["Restore lost warning"],
                                        }
                                    }
                                },
                            },
                        )
                    mcp.call_tool_structured(
                        "tracker.reopen",
                        {
                            "project_id": project,
                            "run_plan_id": plan_id,
                            "step_id": "build",
                            "reason": "Restore lost warning",
                        },
                    )
                    status = "repair"
                elif repair:
                    assert git(tree, "write-tree") == candidate["tree"]
                    if not interrupted:
                        assert (tree / "fix").read_text() == "warning restored"
                    outputs = {
                        "assessment": {
                            "verdict": "PASS",
                            "tree": candidate["tree"],
                            "evidence": "verified",
                        }
                    }
                else:
                    outputs = {"assessment": {"verdict": "BLOCK", "evidence": "No proof"}}
            else:
                receipt = {"outcome": "blocked"}
                if repair:
                    assessment = dependencies["review"]["assessment"]
                    assert (
                        assessment["verdict"] == "PASS" and candidate["tree"] == assessment["tree"]
                    )
                    seal_reviewed_tree(assessment["tree"], rejected)
                if repair and not interrupted:
                    # Publish to a temporary local origin and simulate the GitHub URL.
                    git(tree, "push", "origin", "HEAD:refs/heads/stackos/ENG-123")
                    assert git(root, "rev-parse", "stackos/ENG-123^{tree}") == assessment["tree"]
                    url = "https://github.com/example/project/pull/42"
                    receipt.update(outcome="published", pr_url=url)
                    comment["input_json"]["body"] = bounded_slice.summary(url)
                sent = mcp.call_tool_structured("action.execute", comment)
                created = sent["data"]["output_json"]["data"]["commentCreate"]
                assert created["success"]
                outputs = {"receipt": {**receipt, "comment_ref": created["comment"]["comment_ref"]}}
        return AgentRunResult(
            0,
            thread_id=thread,
            result=generic_result(status, outputs),
        )

    monkeypatch.setattr(task_delivery, "run_agent", execute)
    client.app.state.scheduler.add_listener(
        lambda event: done.set() if event.job_id.startswith("task-delivery:") else None,
        EVENT_JOB_EXECUTED,
    )
    monkeypatch.setattr(operation_commands, "_api_request", request)
    result = CliRunner().invoke(app, ["run", "ENG-123"], catch_exceptions=False)
    assert result.exit_code == 0, (result.output, list(calls))
    handoff = calls["tracker.startDelivery"]
    assert handoff["task_key"] == f"workflow-{handoff['run_plan_id']}"
    assert handoff["step_id"] == "build"
    assert handoff["project_dir"] == str(root)
    assert "run_token" not in handoff
    assert calls["runPlan.create"]["inputs_json"] == {"goal": "ENG-123"}
    assert results["runPlan.start"]["data"]["run_token"] not in result.output
    assert len(result.output.splitlines()) <= 5
    assert done.wait(45)
    assert phases == ["delivery", "review"] * (2 if repair else 1) + ["delivery"]
    assert len(httpx_mock.get_requests()) == 3
    assert results["tracker.startDelivery"]["data"]["status"] == "queued"
    steps = results["runPlan.create"]["data"]["steps"]
    build, review, handoff = steps
    review_instructions = " ".join(review["instructions_json"])
    assert "tracker.reopen" in review_instructions
    for key in ("tree", "candidate", "verdict", "evidence", "required_fixes"):
        assert f'"{key}"' in review_instructions
    assert "candidate.tree == tree" in review_instructions
    assert "review_repair.tree" in " ".join(build["instructions_json"])
    assert "--rejected" in " ".join(build["instructions_json"])
    assert "linear.issues.search" in build["action_refs_json"]
    assert "linear.comments.create" not in build["action_refs_json"]
    assert not review["action_refs_json"]
    assert "linear.comments.create" in handoff["action_refs_json"]
    response = client.post(
        "/api/v1/operations/runPlan.get/call",
        json={
            "arguments": {
                "project_id": project,
                "run_plan_id": calls["runPlan.start"]["run_plan_id"],
                "response_mode": "raw",
            }
        },
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert response.json()["status"] == "completed"


@pytest.mark.parametrize("stop", ["workspace.resolve", "runPlan.validate", "tracker.startDelivery"])
def test_run_stops_at_failed_boundary(tmp_path, monkeypatch, stop):
    monkeypatch.chdir(tmp_path)
    names = []
    replies = {
        "workspace.resolve": {
            "project_id": 1,
            "binding": {"last_known_root": str(tmp_path), "project_id": 1},
        },
        "runPlan.validate": {"valid": True},
        "runPlan.create": {"data": {"id": 13}},
        "runPlan.start": {"data": {"run_token": "secret-token"}},
        "runPlan.claimStep": {"data": {"step_id": "prepare"}},
        "tracker.startDelivery": {"data": {"status": "queued"}},
        "runPlan.abort": {"data": {"status": "aborted"}},
    }

    def call(name, args, *, quiet_errors):
        names.append(name)
        if name == "runPlan.validate":
            assert args["inputs_json"] == {"topic": "research"}
            assert args["enforce_required_inputs"] is True
        if name == stop:
            if name == "workspace.resolve":
                return {"needs_connect": True}
            if name == "runPlan.validate":
                return {"valid": False}
            raise operation_commands.DaemonAPIError(403, "raw secret-token")
        return replies[name]

    monkeypatch.setattr(operation_commands, "_operation_call", call)
    result = CliRunner().invoke(
        app, ["run", "research", "--workflow", "example.topic", "--input-key", "topic"]
    )
    assert result.exit_code == 1
    expected = list(replies)[: list(replies).index(stop) + 1]
    if stop == "tracker.startDelivery":
        expected.append("runPlan.abort")
    assert names == expected
    assert "secret-token" not in result.output
    if stop == "tracker.startDelivery":
        assert "13" in result.output
