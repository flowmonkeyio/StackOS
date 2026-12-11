"""Project-scoped native browser lifecycle and selected-session handoff."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from stackos.browser.runtime import (
    NativeSessionState,
    browser_profile_dir,
    get_browser_runtime,
    gstack_state_file,
    safe_browser_key,
)
from stackos.config import Settings, get_settings
from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import WriteEnvelope
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations._helpers import operation_spec
from stackos.operations.access_policy import ServerAccessPolicy
from stackos.operations.browser_contracts import (
    BrowserProfileCreateInput,
    BrowserProfileListInput,
    BrowserRuntimeStatusInput,
    BrowserSessionListInput,
    BrowserSessionRefInput,
    BrowserSessionStartInput,
)
from stackos.operations.spec import OperationSpec
from stackos.repositories.base import Page
from stackos.repositories.browser import (
    BrowserProfileOut,
    BrowserRepository,
    BrowserRuntimeStatusOut,
    BrowserSessionOut,
)


def _settings(ctx: MCPContext) -> Settings:
    return ctx.extras.get("settings") or get_settings()


def _server(ctx: MCPContext) -> bool:
    return getattr(_settings(ctx), "process_role", "standalone") == "server"


def _remote_session(row: BrowserSessionOut) -> BrowserSessionOut:
    # Server rows own identity only. Native observations and paths belong to the computer.
    return row.model_copy(
        update={
            "status": "unavailable",
            "healthy": None,
            "native_cli": None,
            "repair": "Use the connected computer's runtime CLI or native MCP session.",
        }
    )


def _native_session_args(
    *, ctx: MCPContext, project_id: int, session_ref: str, profile_ref: str, profile_key: str
) -> dict[str, Any]:
    data_dir = Path(_settings(ctx).data_dir)
    return {
        "session_ref": session_ref,
        "profile_ref": profile_ref,
        "profile_dir": browser_profile_dir(
            data_dir, project_id=project_id, profile_key=profile_key
        ),
        "state_file": gstack_state_file(
            data_dir,
            project_id=project_id,
            profile_key=profile_key,
            session_key=session_ref.rsplit(":", 1)[-1],
        ),
        "data_dir": data_dir,
    }


async def _inspect_project_sessions(
    repo: BrowserRepository, ctx: MCPContext, project_id: int
) -> dict[str, NativeSessionState]:
    states = {}
    for item in repo.list_sessions(project_id=project_id).items:
        row, profile = repo.get_session(project_id=project_id, session_ref=item.session_ref)
        states[row.session_ref] = await get_browser_runtime().inspect_session(
            **_native_session_args(
                ctx=ctx,
                project_id=project_id,
                session_ref=row.session_ref,
                profile_ref=profile.profile_ref,
                profile_key=profile.profile_key,
            )
        )
    repo.reconcile_sessions(project_id=project_id, states=states)
    return states


async def _browser_runtime_status(
    inp: BrowserRuntimeStatusInput, ctx: MCPContext, _emit: ProgressEmitter
) -> BrowserRuntimeStatusOut:
    if _server(ctx):
        return BrowserRuntimeStatusOut(
            provider="gstack",
            package_installed=False,
            package_version=None,
            browser_downloaded=False,
            live_session_refs=[],
            repair="Browser runtime readiness is available only on the connected computer.",
        )
    states = {}
    if inp.project_id is not None:
        states = await _inspect_project_sessions(
            BrowserRepository(context_target(ctx)), ctx, inp.project_id
        )
    status = (
        get_browser_runtime()
        .status(data_dir=Path(_settings(ctx).data_dir))
        .to_dict(project_id=inp.project_id)
    )
    status["live_session_refs"] = [ref for ref, state in states.items() if state.owned]
    return BrowserRuntimeStatusOut.model_validate(status)


async def _browser_profile_create(
    inp: BrowserProfileCreateInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserProfileOut]:
    key = safe_browser_key(inp.profile_key)
    env = BrowserRepository(context_target(ctx)).create_profile(
        project_id=inp.project_id,
        profile_key=key,
        name=inp.name or key,
        metadata_json=inp.metadata_json,
    )
    return WriteEnvelope(data=env.data, run_id=ctx.run_id, project_id=inp.project_id)


async def _browser_profile_list(
    inp: BrowserProfileListInput, ctx: MCPContext, _emit: ProgressEmitter
) -> Page[BrowserProfileOut]:
    return BrowserRepository(context_target(ctx)).list_profiles(project_id=inp.project_id)


async def _browser_session_start(
    inp: BrowserSessionStartInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserSessionOut]:
    repo = BrowserRepository(context_target(ctx))
    if inp.profile_ref:
        profile = repo.get_profile(project_id=inp.project_id, profile_ref=inp.profile_ref)
    else:
        key = safe_browser_key(inp.profile_key)
        env = repo.create_profile(
            project_id=inp.project_id,
            profile_key=key,
            name=inp.name or key,
            metadata_json=inp.metadata_json,
        )
        profile = repo.get_profile(project_id=inp.project_id, profile_ref=env.data.profile_ref)
    session_ref = repo.session_ref(
        project_id=inp.project_id,
        profile_key=profile.profile_key,
        session_key=safe_browser_key(inp.session_key),
    )
    if _server(ctx):
        result = repo.create_or_update_session(
            project_id=inp.project_id,
            profile=profile,
            session_ref=session_ref,
            metadata_json=inp.metadata_json,
            native_status="unavailable",
        )
        return WriteEnvelope(
            data=_remote_session(result.data), run_id=ctx.run_id, project_id=inp.project_id
        )
    runtime = get_browser_runtime()
    native_args = _native_session_args(
        ctx=ctx,
        project_id=inp.project_id,
        session_ref=session_ref,
        profile_ref=profile.profile_ref,
        profile_key=profile.profile_key,
    )
    state = await runtime.start_session(
        **native_args, admit=lambda: repo.require_project(inp.project_id)
    )
    repo.create_or_update_session(
        project_id=inp.project_id,
        profile=profile,
        session_ref=session_ref,
        metadata_json=inp.metadata_json,
    )
    repo.reconcile_sessions(project_id=inp.project_id, states={session_ref: state})
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=session_ref)
    native_cli = await runtime.session_context(**native_args, observed=state)
    return WriteEnvelope(
        data=repo.session_out(
            row,
            profile,
            state=state,
            include_native_cli=True,
            native_cli=native_cli.to_dict(),
        ),
        run_id=ctx.run_id,
        project_id=inp.project_id,
    )


async def _browser_session_stop(
    inp: BrowserSessionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserSessionOut]:
    repo = BrowserRepository(context_target(ctx))
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=inp.session_ref)
    if _server(ctx):
        return WriteEnvelope(
            data=_remote_session(repo.session_out(row, profile)),
            run_id=ctx.run_id,
            project_id=inp.project_id,
        )
    state = await get_browser_runtime().stop_session(
        **_native_session_args(
            ctx=ctx,
            project_id=inp.project_id,
            session_ref=row.session_ref,
            profile_ref=profile.profile_ref,
            profile_key=profile.profile_key,
        )
    )
    repo.reconcile_sessions(project_id=inp.project_id, states={row.session_ref: state})
    return WriteEnvelope(
        data=repo.session_out(row, profile, state=state),
        run_id=ctx.run_id,
        project_id=inp.project_id,
    )


async def _browser_session_list(
    inp: BrowserSessionListInput, ctx: MCPContext, _emit: ProgressEmitter
) -> Page[BrowserSessionOut]:
    repo = BrowserRepository(context_target(ctx))
    if _server(ctx):
        page = repo.list_sessions(project_id=inp.project_id)
        return Page(
            items=[_remote_session(row) for row in page.items], total_estimate=page.total_estimate
        )
    states = await _inspect_project_sessions(repo, ctx, inp.project_id)
    page = repo.list_sessions(project_id=inp.project_id)
    return Page(
        items=[
            repo.session_out(
                *repo.get_session(project_id=inp.project_id, session_ref=item.session_ref),
                state=states[item.session_ref],
            )
            for item in page.items
        ],
        total_estimate=page.total_estimate,
    )


async def _browser_session_status(
    inp: BrowserSessionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> BrowserSessionOut:
    repo = BrowserRepository(context_target(ctx))
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=inp.session_ref)
    if _server(ctx):
        return _remote_session(repo.session_out(row, profile))
    runtime = get_browser_runtime()
    native_args = _native_session_args(
        ctx=ctx,
        project_id=inp.project_id,
        session_ref=row.session_ref,
        profile_ref=profile.profile_ref,
        profile_key=profile.profile_key,
    )
    state = await runtime.inspect_session(**native_args)
    repo.reconcile_sessions(project_id=inp.project_id, states={row.session_ref: state})
    native_cli = await runtime.session_context(**native_args, observed=state)
    return repo.session_out(
        row,
        profile,
        state=state,
        include_native_cli=True,
        native_cli=native_cli.to_dict(),
    )


def operation_specs() -> list[OperationSpec]:
    control = "direct-browser-control-or-run-plan-step-grant"
    definitions = (
        (
            "browser.runtime.status",
            "Inspect installed gstack runtime readiness.",
            BrowserRuntimeStatusInput,
            BrowserRuntimeStatusOut,
            _browser_runtime_status,
            False,
        ),
        (
            "browser.profile.create",
            "Create or update a persistent browser profile.",
            BrowserProfileCreateInput,
            WriteEnvelope[BrowserProfileOut],
            _browser_profile_create,
            True,
        ),
        (
            "browser.profile.list",
            "List project browser profiles.",
            BrowserProfileListInput,
            Page[BrowserProfileOut],
            _browser_profile_list,
            False,
        ),
        (
            "browser.session.start",
            "Create or reuse a visible native gstack session.",
            BrowserSessionStartInput,
            WriteEnvelope[BrowserSessionOut],
            _browser_session_start,
            True,
        ),
        (
            "browser.session.list",
            "Discover project sessions from owned native state.",
            BrowserSessionListInput,
            Page[BrowserSessionOut],
            _browser_session_list,
            False,
        ),
        (
            "browser.session.status",
            "Inspect a session and obtain its native CLI context.",
            BrowserSessionRefInput,
            BrowserSessionOut,
            _browser_session_status,
            False,
        ),
        (
            "browser.session.stop",
            "Stop a session and wait for native process retirement.",
            BrowserSessionRefInput,
            WriteEnvelope[BrowserSessionOut],
            _browser_session_stop,
            True,
        ),
    )
    return [
        operation_spec(
            name=name,
            summary=summary,
            input_model=input_model,
            output_model=output_model,
            handler=handler,
            purpose=summary,
            mutating=mutating,
            grant_policy=control if mutating else "direct-read",
            secret_policy="no-secret-output",
            category="browser",
            prerequisites=(
                "Online execution requires the selected computer's runtime CLI/MCP connection.",
            ),
            returns=(
                "Server calls return profile/session metadata only; native state is unavailable.",
                "Connected native clients inspect and execute locally; no server browser fallback.",
            ),
            server_access=ServerAccessPolicy(mode="project_scoped", forbid_repo_root=True),
        )
        for name, summary, input_model, output_model, handler, mutating in definitions
    ]


__all__ = ["operation_specs"]
