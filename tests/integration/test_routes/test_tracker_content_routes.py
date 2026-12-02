from __future__ import annotations

from fastapi.testclient import TestClient

from stackos.auth import derive_ui_token
from tests.integration.test_routes.test_project_privacy import create_project
from tests.integration.test_routes.test_project_privacy import private_api as private_api


def test_verified_human_content_rest_owner_replay_and_scope(private_api):
    from sqlmodel import Session, select

    from stackos.db.models import IdempotencyKey, Project, TrackerRevision
    from stackos.repositories.projects import ProjectRepository
    from stackos.repositories.tracker import TrackerRepository

    api, selected, users, login = private_api
    login("u1")
    owned = [create_project(api, "content-one"), create_project(api, "content-two")]
    login("u2")
    foreign = create_project(api, "content-foreign")
    tasks = {}
    with Session(api.app.state.engine) as writer:
        repo = TrackerRepository(writer)
        ownerless = (
            ProjectRepository(writer)
            .create(slug="content-ownerless", name="Ownerless", domain="example.test")
            .data.id
        )
        for project_id in [*owned, foreign, ownerless]:
            tasks[project_id] = repo.create_task(
                project_id=project_id,
                key="same-key",
                title="Retain title",
                description="Original",
                context_json={"retained": True},
            ).data.task
        repo.create_task(project_id=owned[1], key="other-only", title="Other")
    login("u1")

    def call(project_id, **changes):
        args = {
            "project_id": project_id,
            "task_key": "same-key",
            "expected_updated_at": tasks.get(project_id, tasks[owned[0]]).updated_at.isoformat(),
            "idempotency_key": "shared-intent",
            "description": "",
            "additional_input": "Owner input",
            "response_mode": "raw",
            **changes,
        }
        return api.post(
            "/api/v1/operations/tracker.updateTaskContent/call", json={"arguments": args}
        )

    first = call(owned[0])
    assert first.status_code == 200, first.text
    body = first.json()
    assert set(body) == {"data", "run_id", "project_id"}
    assert body["run_id"] is None
    assert set(body["data"]["task"]) == {"id", "project_id", "key", "description", "updated_at"}
    assert body["data"]["input"]["actor"] == f"server-user:{selected.environment_id}:{users['u1']}"
    assert body["data"]["task"]["description"] == ""
    login("u1")  # A new cookie for the same stable principal replays the old snapshot.
    replay = call(owned[0])
    assert replay.status_code == 200
    expected = {**body["data"], "replayed": True}
    assert replay.json()["data"] == expected
    assert call(owned[0], description="Changed").status_code == 409
    assert call(owned[0], idempotency_key="stale-new").status_code == 409
    assert call(owned[0], task_key="other-only").status_code == 404
    later = call(
        owned[0],
        expected_updated_at=body["data"]["task"]["updated_at"],
        idempotency_key="later",
        description="Later content",
    )
    assert later.status_code == 200
    assert call(owned[0]).json()["data"] == expected
    # project+key and receipt scope are complete identities, even with duplicate keys.
    second = call(owned[1])
    assert second.status_code == 200
    assert second.json()["data"]["request_sha256"] != body["data"]["request_sha256"]
    for project_id in (foreign, ownerless, 999999):
        denied = call(project_id)
        assert denied.status_code == 404
        assert "Owner input" not in denied.text
    with Session(api.app.state.engine) as reader:
        row = reader.get(Project, owned[0])
        row.owner_user_id = users["u2"]
        reader.add(row)
        reader.commit()
    assert call(owned[0]).status_code == 404
    login("u2")
    assert call(owned[0]).status_code == 409
    with Session(api.app.state.engine) as reader:
        assert (
            len(
                reader.exec(
                    select(IdempotencyKey).where(
                        IdempotencyKey.tool_name == "tracker.updateTaskContent"
                    )
                ).all()
            )
            == 3
        )
        assert (
            len(
                reader.exec(
                    select(TrackerRevision).where(TrackerRevision.change_kind == "content")
                ).all()
            )
            == 3
        )
        for project_id in owned:
            current = next(
                task
                for task in TrackerRepository(reader).get(project_id=project_id).tasks
                if task.key == "same-key"
            )
            original = tasks[project_id]
            assert current.model_dump(
                exclude={"description", "context_json", "updated_at"}
            ) == original.model_dump(exclude={"description", "context_json", "updated_at"})
            assert current.context_json["retained"] is True


def test_verified_content_refuses_issued_runtime_workflow_and_recovery_authority(private_api):
    from sqlmodel import Session, select

    from stackos.db.models import IdempotencyKey, TrackerRevision, UserSession
    from stackos.repositories.run_plans import RunPlanRepository
    from stackos.repositories.tracker import TrackerRepository

    api, _selected, users, login = private_api
    login("u1")
    project_id = create_project(api, "content-authority")
    with Session(api.app.state.engine) as writer:
        repo = TrackerRepository(writer)
        task = repo.create_task(project_id=project_id, key="authority", title="Authority").data.task
        plans = RunPlanRepository(writer)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "content-authority",
                "title": "Authority",
                "grants": {"step_tools": {"work": ["resource.upsert"]}},
                "steps": [{"id": "work", "title": "Work"}],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id).data
        plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="work")
        before = repo.get(project_id=project_id, task_key=task.key).tasks[0]
        content_revisions = len(
            writer.exec(
                select(TrackerRevision).where(TrackerRevision.change_kind == "content")
            ).all()
        )
    args = {
        "project_id": project_id,
        "task_key": task.key,
        "expected_updated_at": before.updated_at.isoformat(),
        "idempotency_key": "denied",
        "description": "Must not write",
        "response_mode": "raw",
    }

    def call(arguments=args, headers=None):
        return api.post(
            "/api/v1/operations/tracker.updateTaskContent/call",
            json={"arguments": arguments},
            headers=headers,
        )

    assert call({**args, "run_token": started.run_token}).status_code == 422
    assert (
        call({**args, "actor": "local-user:operator", "trusted_local_admin": True}).status_code
        == 422
    )
    issued = api.post(
        "/api/v1/operations/localRuntime.authorize/call",
        json={"arguments": {"project_id": project_id, "response_mode": "raw"}},
    )
    assert issued.status_code == 200, issued.text
    assert (
        call(
            headers={
                "Authorization": "Bearer " + issued.json()["credential"],
                "X-StackOS-Client-Surface": "cli",
            }
        ).status_code
        == 403
    )
    with Session(api.app.state.engine) as writer:
        for row in writer.exec(select(UserSession).where(UserSession.user_id == users["u1"])).all():
            row.recovery = True
            writer.add(row)
        writer.commit()
    assert call().status_code == 403
    api.cookies.clear()
    assert call().status_code == 401
    with Session(api.app.state.engine) as reader:
        assert (
            TrackerRepository(reader).get(project_id=project_id, task_key=task.key).tasks[0]
            == before
        )
        assert (
            len(
                reader.exec(
                    select(TrackerRevision).where(TrackerRevision.change_kind == "content")
                ).all()
            )
            == content_revisions
        )
        assert (
            reader.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.tool_name == "tracker.updateTaskContent"
                )
            ).all()
            == []
        )


def test_console_can_edit_task_content_without_changing_lifecycle(api: TestClient, project_id: int):
    created = api.post(
        "/api/v1/operations/tracker.createTask/call",
        json={
            "arguments": {
                "project_id": project_id,
                "key": "content",
                "title": "Content",
                "response_mode": "raw",
            }
        },
    )
    assert created.status_code == 200, created.text
    task = created.json()["data"]["task"]
    token = api.headers["authorization"].removeprefix("Bearer ")
    response = api.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={"authorization": f"Bearer {derive_ui_token(token)}"},
        json={
            "arguments": {
                "project_id": project_id,
                "task_key": task["key"],
                "expected_updated_at": task["updated_at"],
                "idempotency_key": "content-intent",
                "description": "Updated description",
                "additional_input": "Check narrow screens.",
            }
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["task"]["description"] == "Updated description"
    assert data["task"]["status"] == task["status"]
    assert data["input"]["text"] == "Check narrow screens."
    assert data["replayed"] is False
    assert response.headers["cache-control"] == "no-store"

    replay = api.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={"authorization": f"Bearer {derive_ui_token(token)}"},
        json={
            "arguments": {
                "project_id": project_id,
                "task_key": task["key"],
                "expected_updated_at": task["updated_at"],
                "idempotency_key": "content-intent",
                "description": "Updated description",
                "additional_input": "Check narrow screens.",
            }
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["data"]["replayed"] is True
    assert replay.json()["data"]["rev"] == data["rev"]


def test_console_content_schema_rejects_execution_fields_and_invalid_intent(
    api: TestClient, project_id: int
):
    task = api.post(
        "/api/v1/operations/tracker.createTask/call",
        json={
            "arguments": {
                "project_id": project_id,
                "key": "strict-content",
                "title": "Strict",
                "response_mode": "raw",
            }
        },
    ).json()["data"]["task"]
    token = api.headers["authorization"].removeprefix("Bearer ")
    headers = {"authorization": f"Bearer {derive_ui_token(token)}"}
    arguments = {
        "project_id": project_id,
        "task_key": task["key"],
        "expected_updated_at": task["updated_at"],
        "idempotency_key": "strict-intent",
        "description": "Allowed content",
    }
    invalid = [
        {"status": "complete"},
        {"title": "Other"},
        {"goal": "Changed"},
        {"owner": "attacker"},
        {"actor": "agent"},
        {"priority_key": "p0"},
        {"lane_key": "done"},
        {"dependency_keys": []},
        {"run_id": 1},
        {"run_token": "caller-run"},
        {"source_json": {}},
        {"context_json": {}},
        {"completion_evidence_json": {}},
        {"description": None},
        {"description": 1},
        {"additional_input": "  "},
        {"additional_input": None},
        {"response_mode": "ack"},
        {"expected_etag": "unused"},
        {"idempotency_key": ""},
        {"project_id": True},
    ]
    for extra in invalid:
        response = api.post(
            "/api/v1/operations/tracker.updateTaskContent/call",
            headers=headers,
            json={"arguments": {**arguments, **extra}},
        )
        assert response.status_code == 422, (extra, response.text)
    for missing in ("expected_updated_at", "idempotency_key", "description"):
        response = api.post(
            "/api/v1/operations/tracker.updateTaskContent/call",
            headers=headers,
            json={"arguments": {key: value for key, value in arguments.items() if key != missing}},
        )
        assert response.status_code == 422, (missing, response.text)
    saved = api.post(
        "/api/v1/operations/tracker.get/call",
        json={
            "arguments": {
                "project_id": project_id,
                "task_key": task["key"],
                "response_mode": "raw",
            }
        },
    ).json()["tasks"][0]
    assert saved == task
    forbidden = api.post(
        "/api/v1/operations/tracker.updateTask/call",
        headers=headers,
        json={
            "arguments": {
                "project_id": project_id,
                "task_key": task["key"],
                "patch_json": {"status": "complete"},
            }
        },
    )
    assert forbidden.status_code == 403


def test_content_conflicts_and_project_scope_are_explicit(api: TestClient, project_id: int):
    task = api.post(
        "/api/v1/operations/tracker.createTask/call",
        json={
            "arguments": {
                "project_id": project_id,
                "key": "conflict-content",
                "title": "Conflict",
                "response_mode": "raw",
            }
        },
    ).json()["data"]["task"]
    arguments = {
        "project_id": project_id,
        "task_key": task["key"],
        "expected_updated_at": task["updated_at"],
        "idempotency_key": "once",
        "description": "First edit",
    }
    path = "/api/v1/operations/tracker.updateTaskContent/call"
    assert api.post(path, json={"arguments": arguments}).status_code == 200
    changed = api.post(path, json={"arguments": {**arguments, "description": "Different edit"}})
    assert changed.status_code == 409, changed.text
    stale = api.post(path, json={"arguments": {**arguments, "idempotency_key": "fresh-intent"}})
    assert stale.status_code == 409, stale.text
    assert "current_updated_at" in stale.text
    other_response = api.post(
        "/api/v1/projects",
        json={
            "slug": "other-content",
            "name": "Other content",
            "domain": "example.com",
            "locale": "en-US",
        },
    )
    assert other_response.status_code == 201, other_response.text
    other = other_response.json()["data"]["id"]
    missing = api.post(path, json={"arguments": {**arguments, "project_id": other}})
    assert missing.status_code == 404, missing.text
