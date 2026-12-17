"""Resolve one authenticated StackOS browser session for each local CLI invocation."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stackos.browser.identity import BROWSER_PROVIDER, owner_file, project_id_from_session_ref

if TYPE_CHECKING:
    from stackos.config import Settings

_USAGE = "Usage: stackos.browser --session <full-session-ref> COMMAND [args]"


def get_settings() -> Settings:
    # Local help and malformed selectors need no configuration or daemon.
    from stackos.config import get_settings as resolve

    return resolve()


def _api_request(method: str, path: str, *, settings: Settings, body: dict[str, Any]) -> Any:
    from stackos.cli_transport import _read_daemon_token, daemon_request

    return daemon_request(
        method, path, body=body, settings=settings, token=_read_daemon_token(settings)
    )


def _lifecycle(
    action: str, project_id: int, session_ref: str, settings: Settings
) -> dict[str, Any]:
    _, project, profile, session = session_ref.split(":")
    profile_ref = f"browser-profile:{project}:{profile}"
    args: dict[str, Any] = {"project_id": project_id, "response_mode": "raw"}
    if action == "start":
        args.update(profile_ref=profile_ref, session_key=session)
    else:
        args["session_ref"] = session_ref
    result = _api_request(
        "POST",
        f"/api/v1/operations/browser.session.{action}/call",
        body={"arguments": args},
        settings=settings,
    )
    if action != "status" and isinstance(result, dict):
        result = result.get("data")
    if (
        not isinstance(result, dict)
        or result.get("project_id") != project_id
        or result.get("session_ref") != session_ref
        or result.get("profile_ref") != profile_ref
        or result.get("provider") != BROWSER_PROVIDER
    ):
        raise ValueError("The daemon did not confirm the selected Playwright session.")
    return result


def _run(project_id: int, session_ref: str, argv: list[str]) -> str:
    # Use the same daemon and data directory for the entire command.
    settings = get_settings()
    # Explicit start may reopen a known session, never create an unknown ref.
    info = _lifecycle("status", project_id, session_ref, settings)
    running = info.get("status") == "running" and info.get("healthy") is True
    if argv in (["start"], ["restart"], ["stop"], ["status"]):
        if argv == ["stop"] and info.get("status") == "stale":
            raise ValueError(info.get("repair") or "This session no longer owns a browser.")
        if argv in (["restart"], ["stop"]) and info.get("status") not in {"stale", "stopped"}:
            info = _lifecycle("stop", project_id, session_ref, settings)
            if info.get("status") != "stopped":
                raise ValueError("Browser retirement was not confirmed. Check session status.")
        if argv == ["restart"] or (argv == ["start"] and not running):
            info = _lifecycle("start", project_id, session_ref, settings)
            if info.get("healthy") is not True:
                raise ValueError("Browser did not start. Check session status.")
        return json.dumps(
            {key: info.get(key) for key in ("session_ref", "status", "healthy", "repair")}
        )
    if not running:
        raise ValueError(
            info.get("repair") or "Open the selected session with browser.session.start."
        )
    import asyncio

    from stackos.browser import ipc

    context = info.get("native_cli")
    profile_key = session_ref.split(":")[2]
    state_file = owner_file(settings.data_dir, project_id=project_id, profile_key=profile_key)
    owner = ipc.read_owner(state_file)
    if (
        owner is None
        or owner.session_ref != session_ref
        or not isinstance(context, dict)
        or context.get("instance_id") != owner.instance_id
    ):
        raise ValueError("Session changed or cannot be verified. Check browser.session.status.")
    return asyncio.run(ipc.request(owner, "execute", timeout=120, argv=argv, cwd=Path.cwd()))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2 or args[0] != "--session":
        print(_USAGE, file=sys.stderr)
        return 2
    session_ref = args[1]
    try:
        project_id = project_id_from_session_ref(session_ref)
    except ValueError as exc:
        print(f"{exc}\n{_USAGE}", file=sys.stderr)
        return 2
    command = args[2:]
    if not command or command in (["--help"], ["-h"]):
        from stackos.browser.commands import HELP

        print(HELP)
        return 0
    import typer

    from stackos.cli_transport import DaemonAPIError

    try:
        result = _run(project_id, session_ref, command)
        if result:
            print(result, end="" if result.endswith("\n") else "\n")
    except typer.Exit as exc:
        if command == ["tabs"] and isinstance(exc, DaemonAPIError) and exc.local_permission_denied:
            print(
                "If authorized, request normal host approval only for this same read-only "
                "tabs command. Stop if denied.",
                file=sys.stderr,
            )
        return exc.exit_code
    except (OSError, ValueError) as exc:
        print(f"Browser command failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
