"""Workspace and project scoping policy for bridge tool calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .catalog import _bridge_tool_accepts_project_id
from .constants import _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES
from .protocol import _bridge_as_int


def _bridge_scoped_arguments(
    *,
    catalog: dict[str, dict[str, Any]],
    tool_name: str,
    arguments: dict[str, Any],
    scoped_project_id: int | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if scoped_project_id is None or not _bridge_tool_accepts_project_id(catalog, tool_name):
        return dict(arguments), None
    current = arguments.get("project_id")
    if current is None:
        merged = dict(arguments)
        merged["project_id"] = scoped_project_id
        return merged, None
    current_id = _bridge_as_int(current)
    if current_id == scoped_project_id:
        return dict(arguments), None
    return None, {
        "tool": tool_name,
        "scoped_project_id": scoped_project_id,
        "requested_project_id": current,
    }


def _bridge_normalized_path(value: str) -> str:
    try:
        return str(Path(value).expanduser().resolve(strict=False))
    except OSError:
        return str(Path(value).expanduser().absolute())


def _bridge_path_is_same_or_child(path: str, root: str) -> bool:
    normalized_path = _bridge_normalized_path(path)
    normalized_root = _bridge_normalized_path(root)
    return normalized_path == normalized_root or normalized_path.startswith(
        normalized_root.rstrip("/") + "/"
    )


def _bridge_exact_path_match(path: str, expected: str) -> bool:
    return _bridge_normalized_path(path) == _bridge_normalized_path(expected)


def _bridge_apply_expected_argument(
    *,
    out: dict[str, Any],
    tool_name: str,
    field: str,
    expected: str | None,
    path_policy: str | None = None,
) -> dict[str, Any] | None:
    if expected is None:
        return None
    requested = out.get(field)
    if requested is None:
        out[field] = expected
        return None
    if not isinstance(requested, str):
        return {"tool": tool_name, "field": field, "expected": expected, "requested": requested}
    if path_policy == "same-or-child":
        matches = _bridge_path_is_same_or_child(requested, expected)
    elif path_policy == "exact":
        matches = _bridge_exact_path_match(requested, expected)
    else:
        matches = requested == expected
    if matches:
        return None
    return {"tool": tool_name, "field": field, "expected": expected, "requested": requested}


def _bridge_workspace_scoped_arguments(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    runtime: str,
    cwd: str | None,
    repo_fingerprint: str | None,
    git_remote_url: str | None,
    client_session_id: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if tool_name in {"projectSetup.start", "projectSetup.report"}:
        out = dict(arguments)
        error = _bridge_apply_expected_argument(
            out=out,
            tool_name=tool_name,
            field="client_session_id",
            expected=client_session_id,
        )
        return (None, error) if error is not None else (out, None)
    if tool_name not in {
        "workspace.resolve",
        "workspace.startSession",
        "workspace.bootstrap",
        "workspace.connect",
    }:
        return dict(arguments), None

    out = dict(arguments)
    has_host_workspace_hints = any((cwd, repo_fingerprint, git_remote_url))
    if not has_host_workspace_hints and tool_name in {
        "workspace.resolve",
        "workspace.startSession",
        "workspace.bootstrap",
        "workspace.connect",
    }:
        synthetic_anchor_fields = {
            "cwd",
            "last_known_root",
            "repo_fingerprint",
            "git_remote_url",
            "normalized_repo_name",
        }
        supplied = sorted(
            field for field in synthetic_anchor_fields if arguments.get(field) is not None
        )
        if supplied:
            allowed_no_hint_fields = (
                ["workspace_alias"]
                if tool_name in {"workspace.resolve", "workspace.startSession"}
                else ["workspace_alias", "project_id", "project_slug", "project_name"]
            )
            return None, {
                "tool": tool_name,
                "reason": "workspace_anchor_missing_from_host",
                "detail": (
                    "The agent host did not provide a workspace directory, repo "
                    "fingerprint, or git remote. Do not invent directory/repo anchors "
                    "from a desktop/global session; bind by workspace_alias or an "
                    "explicit project identifier instead."
                ),
                "supplied_fields": supplied,
                "allowed_no_hint_fields": allowed_no_hint_fields,
                "repair": {
                    "existing_project": (
                        "Use workspace.connect with project_id, project_slug, "
                        "project_name, or an existing workspace_alias."
                    ),
                    "new_project": (
                        "Use workspace.bootstrap with project_name, project_slug, "
                        "or workspace_alias."
                    ),
                },
            }
    checks: list[tuple[str, str | None, str | None]] = []
    if tool_name in {"workspace.resolve", "workspace.startSession", "workspace.bootstrap"}:
        checks.extend(
            [
                ("cwd", cwd, "same-or-child"),
                ("repo_fingerprint", repo_fingerprint, None),
                ("git_remote_url", git_remote_url, None),
            ]
        )
    if tool_name == "workspace.startSession":
        out.setdefault("runtime", runtime)
        checks.append(("client_session_id", client_session_id, None))
    if tool_name in {"workspace.connect", "workspace.bootstrap"}:
        checks.extend(
            [
                ("repo_fingerprint", repo_fingerprint, None),
                ("git_remote_url", git_remote_url, None),
                ("last_known_root", cwd, "exact"),
            ]
        )

    for field, expected, path_policy in checks:
        error = _bridge_apply_expected_argument(
            out=out,
            tool_name=tool_name,
            field=field,
            expected=expected,
            path_policy=path_policy,
        )
        if error is not None:
            return None, error
    return out, None


def _bridge_scope_visibility_error(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    has_workspace_hints: bool,
    scoped_project_id: int | None,
    workspace_scope_error: str | None,
    global_session: bool | None = None,
    accepts_project_id: bool = False,
) -> dict[str, Any] | None:
    if tool_name in {
        "workspace.resolve",
        "workspace.startSession",
    }:
        return None
    if workspace_scope_error is not None:
        return {
            "tool": tool_name,
            "reason": "workspace_scope_failed",
            "detail": workspace_scope_error,
            "hint": "Check the bridge diagnostic and retry workspace.resolve before proceeding.",
        }
    if scoped_project_id is not None:
        return None
    if (
        tool_name in _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES
        and arguments.get("project_id") is None
        and tool_name not in {"workspace.bootstrap", "workspace.connect"}
    ):
        return None
    if global_session is None:
        return {
            "tool": tool_name,
            "reason": "session_required",
            "hint": (
                "Call workspace.startSession for the chosen folder. For a known global chat, "
                "pass global_session=true on first startup."
            ),
        }
    if global_session is False and tool_name in {"workspace.bootstrap", "workspace.connect"}:
        return None
    if global_session is False:
        return {
            "tool": tool_name,
            "reason": "workspace_binding_required",
            "hint": "Bind the chosen folder with workspace.startSession or workspace.connect.",
        }
    if tool_name == "workspace.bootstrap" and any(
        arguments.get(key) for key in ("project_name", "project_slug", "workspace_alias")
    ):
        return None
    if accepts_project_id:
        value = arguments.get("project_id")
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            return {
                "tool": tool_name,
                "reason": "project_required",
                "hint": (
                    "Pass an existing positive project_id on each global call, inside arguments "
                    "for toolbox.call or at the top level for direct tools and run discovery."
                    + (
                        " For new setup, supply explicit project metadata or workspace_alias."
                        if tool_name == "workspace.bootstrap"
                        else ""
                    )
                ),
            }
    return None
