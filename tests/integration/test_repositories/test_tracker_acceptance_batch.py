"""Ordered bulk review checks must see exactly the successful preceding changes."""

import pytest
from sqlalchemy import event
from sqlmodel import select

from stackos.db.models import RunPlanStepStatus, TrackerTicket
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from tests.integration.test_repositories.test_tracker import (
    _ticket_create_state,
    _workflow_graph_fixture,
)

_BASIS = {"candidate_revision": "revision-b", "contract_revision": "2", "author": "builder"}


def _complete(key):
    return {
        "status": "complete",
        "completion_evidence_json": {
            "independent_review": {
                "ticket_key": key,
                "basis": _BASIS,
                "reviewer": "tester",
                "decision": "approved",
                "checks": [
                    {
                        "criterion": "tests",
                        "status": "passed",
                        "executed": True,
                        "environment": "test",
                        "evidence_refs": ["report"],
                    }
                ],
            }
        },
    }


@pytest.fixture
def review_batch(session, project_id):
    repo, _, _, parent, _ = _workflow_graph_fixture(session, project_id, review=True)
    for key in ("impl-a", "impl-b"):
        repo.update_ticket(
            project_id=project_id,
            ticket_key=key,
            patch_json={
                "definition_of_done_json": ["tests"],
                "context_json": {"review_basis": _BASIS},
                "status": "in-progress",
            },
        )
    return repo, parent


def _assert_batch(session, project_id, repo, updates, expected_errors):
    args = {
        "project_id": project_id,
        "updates_json": [{"ticket_key": key, "patch_json": patch} for key, patch in updates],
    }
    engine = session.get_bind()
    before = _ticket_create_state(engine, project_id)

    def read_only(_conn, _cursor, statement, *_args):
        assert statement.lstrip().upper().startswith("SELECT")

    event.listen(engine, "before_cursor_execute", read_only)
    try:
        preview = repo.update_ticket_list(**args, dry_run=True).data
    finally:
        event.remove(engine, "before_cursor_execute", read_only)
    assert not session.dirty and not session.new and not session.deleted
    assert _ticket_create_state(engine, project_id) == before
    applied = repo.update_ticket_list(**args).data
    assert [r.index for r in applied.results if r.action == "error"] == expected_errors
    assert [r.error for r in preview.results] == [r.error for r in applied.results]
    assert preview.valid == applied.valid == (not expected_errors)


@pytest.mark.parametrize("reopen", [False, True])
def test_batch_observes_changed_prerequisite_status(session, project_id, review_batch, reopen):
    repo, _ = review_batch
    repo.update_ticket(
        project_id=project_id,
        ticket_key="impl-b",
        patch_json={"add_dependency_keys": ["impl-a"]},
    )
    if reopen:
        repo.update_ticket(
            project_id=project_id, ticket_key="impl-a", patch_json=_complete("impl-a")
        )
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", {"status": "in-progress"} if reopen else _complete("impl-a")),
            ("impl-b", _complete("impl-b")),
        ],
        [1] if reopen else [],
    )


def test_batch_observes_edited_blocking_edges_and_ignores_failures(
    session, project_id, review_batch
):
    repo, _ = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-b", {"add_dependency_keys": ["impl-a"]}),
            ("impl-a", {"status": "complete"}),
            ("impl-b", {"dependency_keys": ["impl-b"]}),
            ("impl-b", _complete("impl-b")),
            ("impl-b", {"remove_dependency_keys": ["impl-a"]}),
            ("impl-b", _complete("impl-b")),
        ],
        [1, 2, 3],
    )


def test_batch_observes_detached_and_restored_workflow_bridge(session, project_id, review_batch):
    repo, parent = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", {"dependency_keys": []}),
            ("impl-b", {"dependency_keys": []}),
            ("impl-b", _complete("impl-b")),
            ("impl-b", {"dependency_keys": [parent]}),
            ("impl-b", _complete("impl-b")),
        ],
        [2],
    )


def test_batch_requires_gate_path_even_when_sibling_completed(session, project_id, review_batch):
    repo, _ = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", _complete("impl-a")),
            ("impl-b", {"lane_key": "verification"}),
            ("impl-b", _complete("impl-b")),
            ("impl-b", {"add_dependency_keys": ["impl-a"]}),
            ("impl-b", _complete("impl-b")),
        ],
        [2],
    )


def test_batch_keeps_declared_gate_lane_through_completion(session, project_id, review_batch):
    repo, _ = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", {"lane_key": "review"}),
            ("impl-b", {"lane_key": "verification"}),
            ("impl-a", _complete("impl-a")),
            ("impl-b", _complete("impl-b")),
        ],
        [],
    )


@pytest.mark.parametrize("step_closed", [False, True])
def test_batch_keeps_written_edge_type_until_dependencies_change(
    session, project_id, review_batch, step_closed
):
    repo, parent = review_batch
    if step_closed:
        mirror = repo.brief(project_id=project_id, ticket_key=parent).ticket
        RunPlanRepository(session).record_step(
            run_plan_id=mirror.run_plan_id,
            run_id=mirror.run_id,
            step_id="deliver",
            status=RunPlanStepStatus.SUCCESS,
            result_json={"summary": "Done"},
        )
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-b", {"parent_ticket_key": "impl-a", "dependency_keys": [parent]}),
            ("impl-b", {"parent_ticket_key": parent}),
            ("impl-b", _complete("impl-b")),
            ("impl-b", {"dependency_keys": [parent]}),
            ("impl-b", _complete("impl-b")),
        ],
        [2],
    )


@pytest.mark.parametrize("nested", [False, True])
def test_review_requires_a_path_from_the_real_step(session, project_id, review_batch, nested):
    repo, parent = review_batch
    if nested:
        mirror = repo.brief(project_id=project_id, ticket_key=parent).ticket
        repo.create_ticket(
            project_id=project_id,
            task_key=mirror.task_key,
            key="bundle",
            title="Bundle",
            parent_ticket_key=parent,
            kind="group",
            run_plan_id=mirror.run_plan_id,
            run_plan_step_id=mirror.run_plan_step_id,
            status="in-progress",
        )
    _assert_batch(
        session,
        project_id,
        repo,
        [
            (
                "impl-b",
                {
                    "parent_ticket_key": "bundle" if nested else None,
                    "dependency_keys": ["bundle"] if nested else [],
                },
            ),
            ("impl-b", _complete("impl-b")),
        ],
        [1],
    )
    result = repo.verify(project_id=project_id, ticket_key="impl-b")
    assert any(not check["passed"] and parent in check["detail"] for check in result.checks)
    if nested:
        _assert_batch(
            session,
            project_id,
            repo,
            [
                ("bundle", {"dependency_keys": [parent]}),
                ("impl-b", _complete("impl-b")),
            ],
            [],
        )


def _exclusion(parent):
    return {
        "delivery_scope": {
            "disposition": "excluded",
            "parent_ticket_key": parent,
            "reason": "Operator excluded scope",
            "source_ref": "operator:scope",
        }
    }


def test_exclusion_settles_containment_only(session, project_id, review_batch):
    repo, parent = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", {"status": "aborted", "metadata_json": _exclusion(parent)}),
            ("impl-b", {"lane_key": "verification", "add_dependency_keys": ["impl-a"]}),
            ("impl-b", _complete("impl-b")),
            ("impl-b", {"remove_dependency_keys": ["impl-a"]}),
            ("impl-b", _complete("impl-b")),
        ],
        [2],
    )
    mirror = repo.brief(project_id=project_id, ticket_key=parent).ticket
    handoff = f"workflow-{mirror.run_plan_id}-handoff"
    repo.update_ticket(
        project_id=project_id, ticket_key=handoff, patch_json={"add_dependency_keys": ["impl-b"]}
    )
    for key in ("impl-b", parent, handoff):
        result = repo.verify(project_id=project_id, ticket_key=key)
        assert all(
            check["passed"] for check in result.checks if check["key"].startswith("workflow-")
        )
    for projection in ("full", "ui"):
        snapshot = repo.get(project_id=project_id, task_key=mirror.task_key, projection=projection)
        assert not any("can bypass" in w or "terminal child" in w for w in snapshot.graph.warnings)
        if projection == "ui":
            assert all(
                "delivery_scope" not in (ticket.metadata_json or {}) for ticket in snapshot.tickets
            )


@pytest.mark.parametrize("marker", [None, {"source_ref": " "}, {"parent_ticket_key": "wrong"}])
def test_bare_or_malformed_exclusion_still_requires_gate_path(
    session, project_id, review_batch, marker
):
    repo, parent = review_batch
    repo.update_ticket(project_id=project_id, ticket_key="impl-a", patch_json={"status": "aborted"})
    if marker:
        # Legacy invalid records must not waive a delivery obligation.
        row = session.exec(select(TrackerTicket).where(TrackerTicket.key == "impl-a")).one()
        row.metadata_json = {"delivery_scope": {**_exclusion(parent)["delivery_scope"], **marker}}
        session.commit()
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-b", {"lane_key": "verification"}),
            ("impl-b", _complete("impl-b")),
        ],
        [1],
    )
    assert any("can bypass" in w for w in repo.get(project_id=project_id).graph.warnings)


@pytest.mark.parametrize("nested", [False, True])
def test_join_must_follow_a_path_inside_its_group(session, project_id, nested):
    repo, plan, step, parent, _ = _workflow_graph_fixture(session, project_id, review=True)
    for key, owner, kind, dependencies in [
        ("bundle", parent, "group", [parent]),
        ("branch", "bundle", "group", ["bundle"]),
        ("leaf", "branch" if nested else parent, "ticket", ["branch"]),
        ("join", "bundle", "ticket", ["leaf"]),
    ]:
        repo.create_ticket(
            project_id=project_id,
            task_key=f"workflow-{plan.id}",
            parent_ticket_key=owner,
            run_plan_id=plan.id,
            run_plan_step_id=step.id,
            key=key,
            title=key,
            kind=kind,
            lane_key="verification" if key == "join" else "implementation",
            dependency_keys=dependencies,
        )
    checks = {
        item["key"]: item["passed"]
        for item in repo.verify(project_id=project_id, ticket_key="join").checks
    }
    assert checks["workflow-step-child-bridge"]
    assert checks["workflow-child-reachable-from-step"] is nested
    assert checks["workflow-child-gate-contained"] is nested
    warnings = repo.get(project_id=project_id, run_plan_id=plan.id).graph.warnings
    assert (
        any("join is attached to bundle but is not reachable" in w for w in warnings) is not nested
    )
    assert any("can bypass delivery work (join)" in w for w in warnings) is not nested


@pytest.mark.parametrize("lane", [" verification ", " done "])
def test_padded_lane_restatement_preserves_terminal_gate(session, project_id, review_batch, lane):
    repo, _ = review_batch
    _assert_batch(
        session,
        project_id,
        repo,
        [
            ("impl-a", {"lane_key": "verification", "add_dependency_keys": ["impl-b"]}),
            ("impl-b", _complete("impl-b")),
            ("impl-a", _complete("impl-a")),
            ("impl-a", {"lane_key": lane}),
        ],
        [],
    )
    result = repo.verify(project_id=project_id, ticket_key="impl-a")
    assert any(c["key"] == "workflow-child-gate-contained" and c["passed"] for c in result.checks)


def test_verify_completed_child_identifies_missing_approval(session, project_id, review_batch):
    repo, _ = review_batch
    args = {"project_id": project_id, "ticket_key": "impl-a"}
    repo.update_ticket(**args, patch_json=_complete("impl-a"))
    # Historical rows may have reached completion before receipt validation existed.
    row = session.exec(select(TrackerTicket).where(TrackerTicket.key == "impl-a")).one()
    row.completion_evidence_json = {}
    session.commit()
    verification = repo.verify(**args)
    assert not verification.ready
    assert any(
        "independent review" in note and "reopen" in note.lower()
        for note in verification.suggested_next_actions
    )


def test_review_group_needs_no_receipt_or_criteria(session, project_id):
    repo, plan, step, parent, _ = _workflow_graph_fixture(session, project_id, review=True)
    repo.create_ticket(
        project_id=project_id,
        task_key=f"workflow-{plan.id}",
        parent_ticket_key=parent,
        run_plan_id=plan.id,
        run_plan_step_id=step.id,
        key="structure",
        title="Structure",
        kind="group",
        dependency_keys=[parent],
    )
    result = repo.verify(project_id=project_id, ticket_key="structure")
    assert result.ready
    assert {"independent-review", "definition-of-done-present"}.isdisjoint(
        check["key"] for check in result.checks
    )


def test_list_create_rejects_blocked_completion_before_write(session, project_id):
    repo = TrackerRepository(session)
    repo.create_task(project_id=project_id, key="plain", title="Plain")
    args = {
        "project_id": project_id,
        "ticket_list_json": {
            "task_key": "plain",
            "tickets": [
                {"key": "done", "title": "Done", "status": "complete", "blocker_reason": "waiting"}
            ],
        },
    }
    before = _ticket_create_state(session.get_bind(), project_id)
    assert not repo.validate_ticket_list(**args).valid
    assert not repo.create_ticket_list(**args).data.valid
    assert _ticket_create_state(session.get_bind(), project_id) == before
