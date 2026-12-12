from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel

import stackos.operations.browser as browser_ops
from stackos.browser.runtime import (
    BrowserRuntime,
    NativeSessionState,
    RuntimeStatus,
)
from stackos.db.connection import make_memory_engine
from stackos.db.models import BrowserProfile, BrowserSession, Project
from stackos.mcp.context import MCPContext
from stackos.mcp.server import ToolRegistry
from stackos.mcp.tools import register_all
from stackos.operations.registry import build_operation_registry
from stackos.repositories.base import NotFoundError, ValidationError
from stackos.repositories.browser import BrowserRepository

BROWSER_OPERATIONS = {
    "browser.runtime.status",
    "browser.profile.create",
    "browser.profile.list",
    "browser.session.start",
    "browser.session.list",
    "browser.session.status",
    "browser.session.stop",
}


@pytest.fixture
def browser_operation_context(tmp_path: Path):
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        project = Project(
            slug="browser-unit",
            name="Browser Unit",
            domain="browser-unit.example.test",
            locale="en-US",
            is_active=True,
        )
        session.add(project)
        session.commit()
        session.refresh(project)
        assert project.id is not None
        profile = BrowserProfile(
            project_id=project.id,
            profile_key="default",
            name="Default",
            provider="gstack",
            profile_ref=f"browser-profile:project-{project.id}:default",
            metadata_json={"purpose": "synthetic proof"},
        )
        session.add(profile)
        session.commit()
        session.refresh(profile)
        assert profile.id is not None
        session_ref = f"browser-session:project-{project.id}:default:default"
        session.add(
            BrowserSession(
                project_id=project.id,
                profile_id=profile.id,
                session_ref=session_ref,
                provider="gstack",
                status="running",
            )
        )
        session.commit()
        ctx = MCPContext(
            session=session,
            request_id="browser-unit",
            project_id=project.id,
            extras={"settings": SimpleNamespace(data_dir=tmp_path / "data")},
        )
        yield project.id, session_ref, ctx, session
    engine.dispose()


def test_browser_surface_contains_only_lifecycle_operations() -> None:
    registry = build_operation_registry()
    assert {
        spec.name for spec in registry.all() if spec.name.startswith("browser.")
    } == BROWSER_OPERATIONS
    for surface in ("mcp", "rest", "cli"):
        assert {
            spec.name for spec in registry.by_surface(surface) if spec.name.startswith("browser.")
        } == BROWSER_OPERATIONS
    tools = ToolRegistry()
    register_all(tools)
    assert tools.get("browser.session.list").read_only
    with pytest.raises(KeyError):
        tools.get("browser.cli.run")


def test_session_ref_parser_is_canonical_and_does_not_normalize() -> None:
    ref = "browser-session:project-42:default:main"

    assert BrowserRepository.project_id_from_session_ref(ref) == 42
    for invalid in (
        "browser-session:project-0:default:main",
        "browser-session:project-42:Default:main",
        "browser-session:project-42:default:main:extra",
        "browser-session:project-42:default:main/escape",
    ):
        with pytest.raises(ValidationError):
            BrowserRepository.project_id_from_session_ref(invalid)


async def test_upgrade_keeps_saved_profile_and_session_identity(browser_operation_context):
    project_id, session_ref, ctx, session = browser_operation_context
    repo = BrowserRepository(session)
    profile = repo.list_profiles(project_id=project_id).items[0]
    assert profile.provider == "playwright"
    assert profile.metadata_json == {"purpose": "synthetic proof"}
    listing = build_operation_registry().get("browser.session.list")
    item = (await listing.handler(listing.input_model(project_id=project_id), ctx, None)).items[0]
    assert item.session_ref == session_ref
    assert item.profile_ref == profile.profile_ref
    assert item.provider == "playwright"
    assert item.status == "stale"
    session.expire_all()
    row, persisted = repo.get_session(project_id=project_id, session_ref=session_ref)
    assert persisted.provider == row.provider == "playwright"


async def test_launch_interruption_preserves_a_discoverable_session(
    browser_operation_context, monkeypatch
):
    project_id, initial_ref, ctx, session = browser_operation_context
    repo = BrowserRepository(session)
    profile = repo.list_profiles(project_id=project_id).items[0]
    ref = initial_ref.rsplit(":", 1)[0] + ":new"
    registry = build_operation_registry()
    runtime = BrowserRuntime()
    monkeypatch.setattr(browser_ops, "get_browser_runtime", lambda: runtime)

    async def interrupt(*, admit, **kwargs):
        admit()
        session.expire_all()
        row, _ = repo.get_session(project_id=project_id, session_ref=ref)
        assert row.status == "starting"
        raise RuntimeError("interrupted")

    monkeypatch.setattr(runtime, "start_session", interrupt)
    start = registry.get("browser.session.start")
    with pytest.raises(RuntimeError, match="interrupted"):
        await start.handler(
            start.input_model(
                project_id=project_id, profile_ref=profile.profile_ref, session_key="new"
            ),
            ctx,
            None,
        )

    async def observe(**kwargs):
        selected = kwargs["session_ref"]
        return NativeSessionState(
            selected,
            profile.profile_ref,
            "running" if selected == ref else "stale",
            selected == ref,
            selected == ref,
            123 if selected == ref else None,
        )

    fresh = BrowserRuntime()
    monkeypatch.setattr(fresh, "inspect_session", observe)
    monkeypatch.setattr(browser_ops, "get_browser_runtime", lambda: fresh)
    listing = registry.get("browser.session.list")
    result = await listing.handler(listing.input_model(project_id=project_id), ctx, None)
    assert [(item.session_ref, item.status) for item in result.items] == [
        (initial_ref, "stale"),
        (ref, "running"),
    ]
    assert repo.get_session(project_id=project_id, session_ref=ref)[0].ended_at is None


async def test_foreign_profile_and_session_cannot_reach_the_worker(browser_operation_context):
    project_id, ref, ctx, session = browser_operation_context
    repo = BrowserRepository(session)
    existing = repo.list_profiles(project_id=project_id).items[0]
    other = Project(
        slug="browser-foreign", name="Foreign", domain="other.example.test", locale="en-US"
    )
    session.add(other)
    session.commit()
    ctx.project_id = other.id
    registry = build_operation_registry()
    for action, selector in (
        ("start", {"profile_ref": existing.profile_ref}),
        ("status", {"session_ref": ref}),
        ("stop", {"session_ref": ref}),
    ):
        op = registry.get(f"browser.session.{action}")
        with pytest.raises(NotFoundError):
            await op.handler(op.input_model(project_id=other.id, **selector), ctx, None)
    session.expire_all()
    row, original = repo.get_session(project_id=project_id, session_ref=ref)
    assert row.provider == original.provider == "gstack"
    assert row.status == "running"
    assert not repo.list_profiles(project_id=other.id).items


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "owned", "healthy"),
    [
        ("running", True, True),
        ("failed", True, False),
        ("stopped", False, False),
        ("stale", False, False),
    ],
)
async def test_selected_status_returns_only_a_healthy_worker_generation(
    browser_operation_context,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    owned: bool,
    healthy: bool,
) -> None:
    project_id, session_ref, ctx, _session = browser_operation_context
    state = NativeSessionState(
        session_ref=session_ref,
        profile_ref=f"browser-profile:project-{project_id}:default",
        status=status,  # type: ignore[arg-type]
        owned=owned,
        healthy=healthy,
        pid=123 if owned else None,
        repair="busy" if status == "failed" else None,
        instance_id="generation",
    )
    runtime = BrowserRuntime()

    async def inspect_session(**kwargs: object) -> NativeSessionState:
        assert kwargs["session_ref"] == session_ref
        return state

    def runtime_status(**_kwargs: object) -> RuntimeStatus:
        return RuntimeStatus(
            provider="playwright",
            package_installed=True,
            package_version="test",
            browser_downloaded=True,
            live_session_refs=[],
        )

    monkeypatch.setattr(runtime, "status", runtime_status)
    monkeypatch.setattr(runtime, "inspect_session", inspect_session)
    monkeypatch.setattr(browser_ops, "get_browser_runtime", lambda: runtime)
    registry = build_operation_registry()
    listing = registry.get("browser.session.list")
    selected = registry.get("browser.session.status")
    diagnosis = registry.get("browser.runtime.status")

    listed = await listing.handler(listing.input_model(project_id=project_id), ctx, None)
    readiness = await diagnosis.handler(diagnosis.input_model(project_id=project_id), ctx, None)
    result = await selected.handler(
        selected.input_model(project_id=project_id, session_ref=session_ref), ctx, None
    )

    assert listed.items[0].native_cli is None
    assert listed.items[0].cli_argv == ["stackos.browser", "--session", session_ref]
    assert listed.items[0].status == status
    assert listed.items[0].healthy is (healthy if owned else None)
    assert listed.items[0].repair == state.repair
    assert (listed.items[0].ended_at is None) is owned
    assert readiness.live_session_refs == ([session_ref] if owned else [])
    assert result.status == status
    assert result.healthy is (healthy if owned else None)
    assert result.native_cli == ({"instance_id": "generation"} if healthy else None)
    assert result.cli_argv == ["stackos.browser", "--session", session_ref]


async def test_selected_status_and_inventory_queries_do_not_scale_with_session_history(
    browser_operation_context,
):
    project_id, initial_ref, ctx, session = browser_operation_context
    repo = BrowserRepository(session)
    _, profile = repo.get_session(project_id=project_id, session_ref=initial_ref)
    for key in range(15):
        session.add(
            BrowserSession(
                project_id=project_id,
                profile_id=profile.id,
                session_ref=initial_ref.rsplit(":", 1)[0] + f":saved-{key}",
                status="running",
            )
        )
    session.commit()
    registry = build_operation_registry()
    selected = registry.get("browser.session.status")
    listing = registry.get("browser.session.list")
    queries: list[str] = []

    @event.listens_for(session.get_bind(), "before_cursor_execute")
    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("SELECT") and "FROM browser_" in statement:
            queries.append(" ".join(statement.split()))

    result = await selected.handler(
        selected.input_model(project_id=project_id, session_ref=initial_ref), ctx, None
    )
    assert result.status == "stale"
    assert len(queries) == 1, queries
    assert "browser_sessions.session_ref" in queries[0].partition(" WHERE ")[2]

    queries.clear()
    page = await listing.handler(listing.input_model(project_id=project_id), ctx, None)
    assert len(page.items) == 16
    assert all(item.status == "stale" for item in page.items)
    # Include state changes and a real commit, which expires ORM rows by default.
    assert len(queries) == 1, queries


async def test_reconciliation_rejects_mismatched_observations_before_writing(
    browser_operation_context, monkeypatch
):
    project_id, ref, ctx, session = browser_operation_context
    runtime = BrowserRuntime()

    async def inspect_session(**kwargs):
        return NativeSessionState(
            session_ref=kwargs["session_ref"] + "-other",
            profile_ref=kwargs["profile_ref"],
            status="running",
            owned=True,
            healthy=True,
            pid=123,
            instance_id="other-generation",
        )

    monkeypatch.setattr(runtime, "inspect_session", inspect_session)
    monkeypatch.setattr(browser_ops, "get_browser_runtime", lambda: runtime)
    selected = build_operation_registry().get("browser.session.status")
    with pytest.raises(ValidationError, match="does not match"):
        await selected.handler(
            selected.input_model(project_id=project_id, session_ref=ref), ctx, None
        )
    assert not session.dirty
    session.expire_all()
    row, profile = BrowserRepository(session).get_session(project_id=project_id, session_ref=ref)
    assert row.provider == profile.provider == "gstack"


@pytest.mark.asyncio
async def test_session_list_reports_only_the_inventory_it_inspected(
    browser_operation_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id, initial_ref, ctx, session = browser_operation_context
    repo = BrowserRepository(session)
    profile = repo.create_profile(
        project_id=project_id, profile_key="late", name="Late", metadata_json=None
    ).data
    late_ref = repo.session_ref(project_id=project_id, profile_key="late", session_key="main")
    runtime = BrowserRuntime()
    inspected: list[str] = []
    inventories: list[int] = []
    fetched: list[str] = []
    session_rows = BrowserRepository.session_rows
    get_session = BrowserRepository.get_session

    def inventory(self: BrowserRepository, *, project_id: int):
        inventories.append(project_id)
        return session_rows(self, project_id=project_id)

    def fetch(self: BrowserRepository, *, project_id: int, session_ref: str):
        fetched.append(session_ref)
        return get_session(self, project_id=project_id, session_ref=session_ref)

    async def inspect(
        *, session_ref: str, profile_ref: str, **_kwargs: object
    ) -> NativeSessionState:
        if not inspected:
            # Reproduce a session being added while the first native probe is pending.
            repo.create_or_update_session(
                project_id=project_id,
                profile=repo.get_profile(project_id=project_id, profile_ref=profile.profile_ref),
                session_ref=late_ref,
                metadata_json=None,
            )
        inspected.append(session_ref)
        return NativeSessionState(
            session_ref=session_ref,
            profile_ref=profile_ref,
            status="failed" if session_ref == initial_ref else "running",
            owned=True,
            healthy=session_ref != initial_ref,
            pid=123,
            repair="busy" if session_ref == initial_ref else None,
        )

    monkeypatch.setattr(BrowserRepository, "session_rows", inventory)
    monkeypatch.setattr(BrowserRepository, "get_session", fetch)
    monkeypatch.setattr(runtime, "inspect_session", inspect)
    monkeypatch.setattr(browser_ops, "get_browser_runtime", lambda: runtime)
    listing = build_operation_registry().get("browser.session.list")
    request = listing.input_model(project_id=project_id)

    first = await listing.handler(request, ctx, None)
    assert first.total_estimate == 1
    assert [item.session_ref for item in first.items] == [initial_ref]
    assert (first.items[0].status, first.items[0].repair) == ("failed", "busy")
    assert inventories == [project_id]
    assert fetched == []
    assert inspected == [initial_ref]

    second = await listing.handler(request, ctx, None)
    assert second.total_estimate == 2
    assert [item.session_ref for item in second.items] == [initial_ref, late_ref]
    assert [item.status for item in second.items] == ["failed", "running"]
    assert inventories == [project_id, project_id]
    assert fetched == []
    assert inspected == [initial_ref, initial_ref, late_ref]
