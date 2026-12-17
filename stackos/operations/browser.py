"""Project-scoped native browser lifecycle and selected-session handoff."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from stackos.browser.runtime import (
    browser_profile_dir,
    get_browser_runtime,
    owner_file,
    safe_browser_key,
)
from stackos.config import get_settings
from stackos.mcp.context import MCPContext
from stackos.mcp.contract import WriteEnvelope
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations._helpers import operation_spec
from stackos.operations.browser_contracts import (
    BrowserProfileCreateInput,
    BrowserProfileListInput,
    BrowserRuntimeStatusInput,
    BrowserSessionListInput,
    BrowserSessionRefInput,
    BrowserSessionStartInput,
)
from stackos.repositories.base import Page
from stackos.repositories.browser import (
    BrowserProfileOut,
    BrowserRepository,
    BrowserRuntimeStatusOut,
    BrowserSessionOut,
)


def _settings(ctx: MCPContext):
    return ctx.extras.get("settings") or get_settings()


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
        "state_file": owner_file(
            data_dir,
            project_id=project_id,
            profile_key=profile_key,
        ),
        "data_dir": data_dir,
    }


async def _inspect_project_sessions(
    repo: BrowserRepository, ctx: MCPContext, project_id: int
) -> tuple[list[BrowserSessionOut], list[str]]:
    # Keep the rows from this inventory. Reconciliation updates them in the same
    # session. Sessions created during native inspection belong to the next list.
    observed = []
    runtime = get_browser_runtime()
    for row, profile in repo.session_rows(project_id=project_id):
        state = await runtime.inspect_session(
            **_native_session_args(
                ctx=ctx,
                project_id=project_id,
                session_ref=row.session_ref,
                profile_ref=profile.profile_ref,
                profile_key=profile.profile_key,
            )
        )
        observed.append((row, profile, state))
    items = repo.reconcile_sessions(project_id=project_id, observed=observed)
    return items, [state.session_ref for _, _, state in observed if state.owned]


async def _browser_runtime_status(
    inp: BrowserRuntimeStatusInput, ctx: MCPContext, _emit: ProgressEmitter
) -> BrowserRuntimeStatusOut:
    live_refs: list[str] = []
    if inp.project_id is not None:
        _, live_refs = await _inspect_project_sessions(
            BrowserRepository(ctx.session), ctx, inp.project_id
        )
    status = (
        get_browser_runtime()
        .status(data_dir=Path(_settings(ctx).data_dir))
        .to_dict(project_id=inp.project_id)
    )
    status["live_session_refs"] = live_refs
    return BrowserRuntimeStatusOut.model_validate(status)


async def _browser_profile_create(
    inp: BrowserProfileCreateInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserProfileOut]:
    key = safe_browser_key(inp.profile_key)
    env = BrowserRepository(ctx.session).create_profile(
        project_id=inp.project_id,
        profile_key=key,
        name=inp.name or key,
        metadata_json=inp.metadata_json,
    )
    return WriteEnvelope(data=env.data, run_id=ctx.run_id, project_id=inp.project_id)


async def _browser_profile_list(
    inp: BrowserProfileListInput, ctx: MCPContext, _emit: ProgressEmitter
) -> Page[BrowserProfileOut]:
    return BrowserRepository(ctx.session).list_profiles(project_id=inp.project_id)


async def _browser_session_start(
    inp: BrowserSessionStartInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserSessionOut]:
    repo = BrowserRepository(ctx.session)
    if inp.profile_ref:
        profile = repo.get_profile(project_id=inp.project_id, profile_ref=inp.profile_ref)
    else:
        key = safe_browser_key(inp.profile_key)
        env = repo.create_profile(
            project_id=inp.project_id,
            profile_key=key,
            name=inp.name,
            metadata_json=inp.metadata_json,
        )
        profile = repo.get_profile(project_id=inp.project_id, profile_ref=env.data.profile_ref)
    session_ref = repo.session_ref(
        project_id=inp.project_id,
        profile_key=profile.profile_key,
        session_key=safe_browser_key(inp.session_key),
    )
    runtime = get_browser_runtime()
    native_args = _native_session_args(
        ctx=ctx,
        project_id=inp.project_id,
        session_ref=session_ref,
        profile_ref=profile.profile_ref,
        profile_key=profile.profile_key,
    )

    def admit() -> None:
        # Make even a launch interrupted by a daemon restart discoverable.
        repo.create_or_update_session(
            project_id=inp.project_id,
            profile=profile,
            session_ref=session_ref,
            metadata_json=inp.metadata_json,
            status="starting",
        )

    state = await runtime.start_session(**native_args, admit=admit)
    repo.create_or_update_session(
        project_id=inp.project_id,
        profile=profile,
        session_ref=session_ref,
        metadata_json=inp.metadata_json,
    )
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=session_ref)
    return WriteEnvelope(
        data=repo.session_out(
            row,
            profile,
            state=state,
            include_native_cli=True,
        ),
        run_id=ctx.run_id,
        project_id=inp.project_id,
    )


async def _browser_session_stop(
    inp: BrowserSessionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> WriteEnvelope[BrowserSessionOut]:
    repo = BrowserRepository(ctx.session)
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=inp.session_ref)
    state = await get_browser_runtime().stop_session(
        **_native_session_args(
            ctx=ctx,
            project_id=inp.project_id,
            session_ref=row.session_ref,
            profile_ref=profile.profile_ref,
            profile_key=profile.profile_key,
        )
    )
    (result,) = repo.reconcile_sessions(project_id=inp.project_id, observed=[(row, profile, state)])
    return WriteEnvelope(
        data=result,
        run_id=ctx.run_id,
        project_id=inp.project_id,
    )


async def _browser_session_list(
    inp: BrowserSessionListInput, ctx: MCPContext, _emit: ProgressEmitter
) -> Page[BrowserSessionOut]:
    repo = BrowserRepository(ctx.session)
    items, _ = await _inspect_project_sessions(repo, ctx, inp.project_id)
    return Page(items=items, total_estimate=len(items))


async def _browser_session_status(
    inp: BrowserSessionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> BrowserSessionOut:
    repo = BrowserRepository(ctx.session)
    row, profile = repo.get_session(project_id=inp.project_id, session_ref=inp.session_ref)
    runtime = get_browser_runtime()
    native_args = _native_session_args(
        ctx=ctx,
        project_id=inp.project_id,
        session_ref=row.session_ref,
        profile_ref=profile.profile_ref,
        profile_key=profile.profile_key,
    )
    state = await runtime.inspect_session(**native_args)
    (result,) = repo.reconcile_sessions(
        project_id=inp.project_id, observed=[(row, profile, state)], include_native_cli=True
    )
    return result


def operation_specs():
    control = "direct-browser-control-or-run-plan-step-grant"
    definitions = (
        (
            "browser.runtime.status",
            "Diagnose Playwright or Chromium setup failures. Skip this check for routine "
            "session discovery.",
            BrowserRuntimeStatusInput,
            BrowserRuntimeStatusOut,
            _browser_runtime_status,
            False,
        ),
        (
            "browser.profile.create",
            "Create or update a persistent profile by profile_key. Session start can create "
            "a profile directly.",
            BrowserProfileCreateInput,
            WriteEnvelope[BrowserProfileOut],
            _browser_profile_create,
            True,
        ),
        (
            "browser.profile.list",
            "Find a saved project profile when its profile_ref or key is unknown. "
            "Use browser.session.list to find running sessions.",
            BrowserProfileListInput,
            Page[BrowserProfileOut],
            _browser_profile_list,
            False,
        ),
        (
            "browser.session.start",
            "Start or reuse managed Playwright Chromium with a saved profile_ref or stable "
            "profile_key and session_key. Start creates missing profiles by key. "
            "Keep session_ref and cli_argv.",
            BrowserSessionStartInput,
            WriteEnvelope[BrowserSessionOut],
            _browser_session_start,
            True,
        ),
        (
            "browser.session.list",
            "List sessions and health. Reuse an authorized healthy session_ref. "
            "If empty and authorized, use browser.session.start with stable keys. "
            "Follow repair hints for a busy profile.",
            BrowserSessionListInput,
            Page[BrowserSessionOut],
            _browser_session_list,
            False,
        ),
        (
            "browser.session.status",
            "Check health and repair guidance for a known session_ref. "
            "Use raw mode for native CLI context.",
            BrowserSessionRefInput,
            BrowserSessionOut,
            _browser_session_status,
            False,
        ),
        (
            "browser.session.stop",
            "Stop a specific session_ref when reuse is no longer needed. "
            "Waits for native process retirement.",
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
        )
        for name, summary, input_model, output_model, handler, mutating in definitions
    ]


__all__ = ["operation_specs"]
