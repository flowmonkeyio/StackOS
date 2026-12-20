"""Exercise the note operations through real daemon adapters in isolated projects."""

import json

from sqlmodel import Session, select

from stackos.auth import derive_ui_token
from stackos.db.models import IdempotencyKey, ProjectEvent
from stackos.operations.registry import build_operation_registry
from stackos.workflows.run_plan_grants import NOTE_WRITE_TOOLS

from .conftest import MCPClient


def test_note_grants_scope_audit_and_replay(mcp_client: MCPClient, seeded_project: dict) -> None:
    project = seeded_project["data"]["id"]
    read = mcp_client.call_tool_structured
    error = mcp_client.call_tool_error
    other = read("project.create", {"name": "Other", "slug": "other", "domain": "other.test"})[
        "data"
    ]["id"]
    args = {
        "project_id": project,
        "path": "Demo.md",
        "body": "# Demo\nPrivate draft #alpha [[Launch]]",
        "idempotency_key": "notes-demo",
    }
    assert error("note.create", args)["code"] == -32007
    plan = read(
        "runPlan.create",
        {
            "project_id": project,
            "run_plan_json": {
                "schema_version": "stackos.run-plan.v1",
                "key": "ops.note-test.run",
                "title": "Note test",
                "grants": {"step_tools": {"record": ["note.create"]}},
                "steps": [{"id": "record", "title": "Write a note"}],
            },
        },
    )["data"]
    started = read("runPlan.start", {"project_id": project, "run_plan_id": plan["id"]})["data"]
    token = started["run_token"]
    granted = {**args, "run_token": token}
    assert error("note.create", granted)["code"] == -32007
    step = {"run_plan_id": plan["id"], "step_id": "record", "run_token": token}
    assert read("runPlan.claimStep", step)["data"]["allowed_tools"] == ["note.create"]
    assert error("note.create", {**granted, "project_id": other})["code"] == -32007
    assert read("note.search", {"project_id": other}) == {"items": [], "total": 0}
    assert read("note.search", {"project_id": project})["total"] == 0
    receipt = read("note.create", granted)
    assert receipt["project_id"] == project and receipt["run_id"]
    note = receipt["data"]
    assert "body" not in note and "Private draft" not in json.dumps(receipt)
    assert read("note.create", {**granted, "response_mode": "raw"}) == {
        **receipt,
        "idempotency_replay": True,
    }
    mismatch = error("note.create", {**granted, "body": "Changed"})
    assert mismatch["code"] == -32008
    assert mismatch["data"]["reason"] == "replay_identity_mismatch"
    assert "note.get" in mismatch["data"]["hint"]
    selected = {"project_id": project, "note_id": note["note_id"]}
    assert (
        error("note.trash", {**selected, "run_token": token, "expected_etag": note["etag"]})["code"]
        == -32007
    )
    assert (
        error("note.get", {**selected, "project_id": other, "run_token": token})["code"] == -32007
    )
    assert read("note.get", {**selected, "run_token": token})["body"] == args["body"]
    assert "body" not in read("note.get", {**selected, "response_mode": "compact"})
    for mode in ("raw", "compact"):
        links = read("note.links", {**selected, "response_mode": mode})
        assert links["source_etag"] == note["etag"]
        assert links["outgoing"][0]["create_path"] == "Launch.md"
        assert links["outgoing"][0]["context"] == "Private draft #alpha Launch"
    page = read("note.search", {"project_id": project, "query": "#alpha", "limit": 1})
    assert page["total"] == 1 and page["items"][0]["etag"] == note["etag"]
    assert page["items"][0]["snippet"] == "Private draft #alpha Launch"
    assert "body" not in page["items"][0]
    assert (
        read("runPlan.recordStep", {**step, "status": "success"})["data"]["status"] == "completed"
    )
    assert error("note.create", granted)["code"] == -32007
    assert error("note.create", args)["code"] == -32007
    with Session(mcp_client.test_client.app.state.engine) as session:
        event = session.exec(
            select(ProjectEvent).where(ProjectEvent.event_type == "note.create")
        ).one()
        assert event.project_id == project and event.run_id == receipt["run_id"]
        assert event.metadata_json["actor"] == "agent"
        assert event.metadata_json["run_plan_id"] == plan["id"]
        assert event.metadata_json["run_plan_step_id"]
        assert event.metadata_json["etag"] == note["etag"]
        assert event.metadata_json["source_ref"] == "note:" + note["note_id"]
        cached = session.exec(
            select(IdempotencyKey).where(IdempotencyKey.tool_name == "note.create")
        ).one()
        assert "Private draft" not in json.dumps([event.metadata_json, cached.response_json])


def test_note_console_lifecycle_and_cli_scope(
    mcp_client: MCPClient, seeded_project: dict, monkeypatch
) -> None:
    from typer.testing import CliRunner

    import stackos.cli.operation_commands as cli_commands
    from stackos.cli import app

    project = seeded_project["data"]["id"]
    client = mcp_client.test_client
    ui = {"Authorization": f"Bearer {derive_ui_token(mcp_client.auth_token)}"}
    admin = {"Authorization": f"Bearer {mcp_client.auth_token}"}
    request = {"arguments": {"project_id": project, "path": "Plan.md", "body": "First draft"}}
    route = "/api/v1/operations/note.create/call"
    assert client.post(route, json=request).status_code == 401
    cli = {**admin, "X-StackOS-Client-Surface": "cli"}
    assert client.post(route, json=request, headers=cli).status_code == 403
    assert client.post(route, json=request, headers=admin).status_code == 403
    assert mcp_client.call_tool_structured("note.search", {"project_id": project})["total"] == 0

    def call(name, **args):
        return client.post(
            f"/api/v1/operations/note.{name}/call",
            headers=ui,
            json={"arguments": {"project_id": project, "response_mode": "raw", **args}},
        )

    invalid = call("create", path="Plan.md", body="token=do-not-persist")
    assert invalid.is_error and "do-not-persist" not in invalid.text
    assert call("create", path="Plan.md", run_token="invalid").status_code == 403
    created = call("create", path="Plan.md", body="First draft").json()["data"]
    selected = {"note_id": created["note_id"]}
    assert call("get", **selected).json()["body"] == "First draft"
    revision = {**selected, "expected_etag": created["etag"]}
    updated = call("update", **revision, body="Second draft").json()["data"]
    assert updated["etag"] != created["etag"]
    assert call("links", **selected).json()["source_etag"] == updated["etag"]
    assert call("update", **revision, body="stale").status_code == 409
    moved = call("move", **selected, path="Next.md", expected_etag=updated["etag"]).json()["data"]
    assert moved["path"] == "Next.md"
    trash = call("trash", **selected, expected_etag=moved["etag"]).json()["data"]
    assert trash["trashed"] and call("search").json()["total"] == 0
    assert call("search", trash=True).json()["total"] == 1
    restored = call("restore", **selected, expected_etag=trash["etag"]).json()["data"]
    assert not restored["trashed"] and restored["note_id"] == selected["note_id"]

    def cli_transport(method, path, *, body=None, **kwargs):
        response = client.request(method, path, json=body, headers=cli)
        response.raise_for_status()
        assert response.headers["cache-control"] == "no-store"
        return response.json()

    monkeypatch.setattr(cli_commands, "_api_request", cli_transport)
    fetched = CliRunner().invoke(
        app,
        ["ops", "call", "note.get", "--input", "-"],
        input=json.dumps({"project_id": project, **selected}),
        catch_exceptions=False,
    )
    assert fetched.exit_code == 0 and json.loads(fetched.stdout)["body"] == "Second draft"
    links = CliRunner().invoke(
        app,
        ["ops", "call", "note.links", "--input", "-"],
        input=json.dumps({"project_id": project, **selected}),
        catch_exceptions=False,
    )
    assert links.exit_code == 0 and json.loads(links.stdout)["source_etag"] == restored["etag"]
    assert call("search", query="#" + "x" * 512).status_code == 200
    assert call("search", query="#" + "x" * 513).status_code == 422
    assert call("search", limit=101).status_code == 422
    assert call("links", **selected, limit=51).status_code == 422
    with Session(client.app.state.engine) as session:
        events = [e for e in session.exec(select(ProjectEvent)) if e.source_type == "note"]
        assert len(events) == 5 and {e.event_type for e in events} == NOTE_WRITE_TOOLS
        assert all(e.run_id is None and e.metadata_json["actor"] == "operator" for e in events)
        assert all("draft" not in str(e) for e in events)


def test_cli_and_http_can_share_a_granted_note_revision(mcp_client, seeded_project, monkeypatch):
    from typer.testing import CliRunner

    import stackos.cli.operation_commands as cli_commands
    from stackos.cli import app

    project = seeded_project["data"]["id"]
    run = mcp_client.call_tool_structured
    plan = {
        "schema_version": "stackos.run-plan.v1",
        "key": "ops.note-clients.run",
        "title": "Edit one note",
        "grants": {"step_tools": {"save": ["note.create", "note.update"]}},
        "steps": [{"id": "save", "title": "Save"}],
    }
    created = run("runPlan.create", {"project_id": project, "run_plan_json": plan})["data"]
    scope = {"project_id": project, "run_plan_id": created["id"]}
    token = run("runPlan.start", scope)["data"]["run_token"]
    step = {**scope, "step_id": "save", "run_token": token}
    run("runPlan.claimStep", step)
    client = mcp_client.test_client
    headers = {"Authorization": f"Bearer {mcp_client.auth_token}"}

    def cli_transport(method, path, *, body=None, **kwargs):
        cli = {**headers, "X-StackOS-Client-Surface": "cli"}
        response = client.request(method, path, json=body, headers=cli)
        response.raise_for_status()
        return response.json()

    monkeypatch.setattr(cli_commands, "_api_request", cli_transport)
    result = CliRunner().invoke(
        app,
        ["ops", "call", "note.create", "--project", str(project), "--input", "-"],
        input=json.dumps(
            {"path": "Demo/Brief.md", "body": "Bring a video. #demo", "run_token": token}
        ),
        catch_exceptions=False,
    )
    assert result.exit_code == 0 and token not in result.stdout
    note = json.loads(result.stdout)["data"]
    selected = {"project_id": project, "note_id": note["note_id"]}
    update = {**selected, "run_token": token, "expected_etag": note["etag"], "body": "Revised"}
    route = "/api/v1/operations/note.update/call"
    saved = client.post(route, headers=headers, json={"arguments": update})
    assert saved.status_code == 200 and saved.json()["data"]["etag"] != note["etag"]
    run("runPlan.recordStep", {**step, "status": "success"})
    update.update(expected_etag=saved.json()["data"]["etag"], body="Too late")
    assert client.post(route, headers=headers, json={"arguments": update}).status_code == 403
    assert run("note.get", selected)["body"] == "Revised"


def test_note_surface_parity():
    for surface in ("mcp", "rest", "cli"):
        specs = build_operation_registry().by_surface(surface)
        notes = {spec.name: spec for spec in specs if spec.name.startswith("note.")}
        assert set(notes) == NOTE_WRITE_TOOLS | {"note.search", "note.get", "note.links"}
        assert {name for name, spec in notes.items() if not spec.read_only} == NOTE_WRITE_TOOLS
        for spec in notes.values():
            spec.input_model.model_validate(spec.examples[0].arguments)
            assert spec.surfaces.rest.browser_safe
            assert set(spec.effective_response_policy.allowed_modes) == {"raw", "compact"}
