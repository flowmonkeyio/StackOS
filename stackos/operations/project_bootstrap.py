"""Project/workspace bootstrap operation contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from stackos.db.models import TrackerItemStatus
from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations._helpers import operation_spec
from stackos.operations.access_policy import ServerAccessPolicy
from stackos.operations.handlers.projects import (
    ProjectCreateInput,
    ProjectGetInput,
    ProjectListInput,
    _project_create,
    _project_get,
    _project_list,
)
from stackos.operations.handlers.workspaces import (
    WorkspaceBindingListOut,
    WorkspaceBootstrapInput,
    WorkspaceConnectInput,
    WorkspaceListBindingsInput,
    WorkspaceResolveInput,
    WorkspaceStartSessionInput,
    WorkspaceUpdateProfileInput,
    _workspace_bootstrap,
    _workspace_connect,
    _workspace_list_bindings,
    _workspace_resolve,
    _workspace_start_session,
    _workspace_update_profile,
)
from stackos.operations.spec import (
    OperationExample,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import Page
from stackos.repositories.projects import ProjectOut, ProjectPortfolioItemOut, ProjectRepository
from stackos.repositories.workspaces import (
    AgentSessionOut,
    WorkspaceBindingOut,
    WorkspaceBootstrapOut,
    WorkspaceResolutionOut,
)


class ProjectPortfolioInput(MCPInput):
    model_config = ConfigDict(extra="forbid")
    project_id: int | None = Field(default=None, ge=1)
    is_active: StrictBool | None = True
    query: str | None = Field(default=None, max_length=300)
    ticket_status: TrackerItemStatus | None = None
    sort: Literal["recent", "name"] = "recent"
    limit: int = Field(default=50, ge=1, le=200)
    after_id: int | None = Field(default=None, ge=1)


async def project_portfolio(
    inp: ProjectPortfolioInput, ctx: MCPContext, _emit: ProgressEmitter
) -> Page[ProjectPortfolioItemOut]:
    return await run_in_threadpool(
        ProjectRepository(context_target(ctx)).portfolio,
        project_id=inp.project_id,
        is_active=inp.is_active,
        query=inp.query,
        ticket_status=inp.ticket_status,
        sort=inp.sort,
        limit=inp.limit,
        after_id=inp.after_id,
    )


def operation_specs() -> list[OperationSpec]:
    return [
        operation_spec(
            name="project.portfolio",
            summary="Read a paginated project portfolio with last recorded work.",
            input_model=ProjectPortfolioInput,
            output_model=Page[ProjectPortfolioItemOut],
            handler=project_portfolio,
            response_policy=OperationResponsePolicy(
                default_mode="compact",
                allowed_modes=("compact", "raw"),
                ack_safe=False,
                compact_notes=(
                    "Keep every bounded project row with latest task and all ticket counts, "
                    "metadata, nullable last_activity_at, next_cursor and total_estimate.",
                ),
            ),
            purpose=(
                "Show project identity, latest task and current default-tracker ticket counts "
                "without payloads or per-project discovery calls. Ticket status filters select "
                "contributing projects before pagination; activity uses task/ticket updates only."
            ),
            grant_policy="local-admin-read",
            mutating=False,
            examples=(
                OperationExample(
                    title="Read recent active projects",
                    arguments={"is_active": True, "sort": "recent", "limit": 50},
                ),
            ),
            returns=(
                "Complete filtered count, stable cursor, safe latest task/action refs. "
                "last_activity_at uses task/action timestamps only; null means no recorded work. "
                "It is not live agent activity.",
            ),
            server_access=ServerAccessPolicy(mode="project_discovery"),
        ),
        OperationSpec(
            name="project.list",
            summary="List StackOS projects for setup and project selection.",
            input_model=ProjectListInput,
            output_model=Page[ProjectOut],
            handler=_project_list,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(enabled=True, path="/api/v1/projects"),
                cli=OperationSurface(enabled=True, command="ops call project.list"),
            ),
            purpose=(
                "Use this during setup when an unbound agent needs to inspect existing "
                "projects before choosing whether to bootstrap a new workspace project."
            ),
            when_to_use=(
                "workspace.resolve returned needs_connect=true and the agent wants to reuse "
                "an existing project.",
                "A human asked the agent to connect the current repo to a named existing project.",
            ),
            returns=(
                "Safe project metadata only: id, slug, name, domain, locale, active flag, "
                "stored order_index and timestamps. Lists and ID cursors follow (order_index, id); "
                "new projects append. Refresh pagination after a concurrent catalog move. "
                "Selected servers return only the verified user's projects.",
            ),
            examples=(OperationExample(title="List projects", arguments={"limit": 20}),),
            mutating=False,
            grant_policy="direct-setup-read",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="project_discovery"),
        ),
        OperationSpec(
            name="project.get",
            summary="Look up one StackOS project by id or slug.",
            input_model=ProjectGetInput,
            output_model=ProjectOut,
            handler=_project_get,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(enabled=True, path="/api/v1/projects/{project_id}"),
                cli=OperationSurface(enabled=True, command="ops call project.get"),
            ),
            purpose="Use this to confirm the project identity before binding a workspace.",
            when_to_use=(
                "The agent has a candidate project id or slug and wants the exact metadata.",
            ),
            returns=(
                "One safe project record, the explicit primary_workspace_binding_id, "
                "resolved project_dir, project_folder_status (ready, directoryless, missing, "
                "unavailable or conflict) and actionable project_folder_issue. Resolution never "
                "chooses a workspace from binding order, sessions or remote names and grants "
                "no file access. Explicit task and saved schedule targets stay independent.",
            ),
            examples=(OperationExample(title="Get project", arguments={"id_or_slug": "acme"}),),
            mutating=False,
            grant_policy="direct-setup-read",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="project_discovery"),
        ),
        OperationSpec(
            name="project.create",
            summary="Create a StackOS project for setup or explicit operator intent.",
            input_model=ProjectCreateInput,
            output_model=WriteEnvelope[ProjectOut],
            handler=_project_create,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(enabled=True, path="/api/v1/projects"),
                cli=OperationSurface(enabled=True, command="ops call project.create"),
            ),
            purpose=(
                "Use this only when explicit project metadata is available. For the normal "
                "agent first-run path from a repo directory, prefer workspace.bootstrap."
            ),
            when_to_use=(
                "The user/operator provided project slug, name, domain, and locale.",
                "The agent intentionally wants to create a project before binding a workspace.",
            ),
            prerequisites=(
                "Use a stable slug; project slugs are immutable.",
                "Do not store repository files or secrets in project metadata.",
            ),
            returns=("A write envelope with the created safe project record.",),
            examples=(
                OperationExample(
                    title="Create project",
                    arguments={
                        "slug": "acme",
                        "name": "Acme",
                        "domain": "example.com",
                        "locale": "en-US",
                    },
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="project_discovery", forbid_run_token=True),
        ),
        OperationSpec(
            name="workspace.startSession",
            summary="Start a workspace session or explicitly select a global task project.",
            input_model=WorkspaceStartSessionInput,
            output_model=WriteEnvelope[AgentSessionOut],
            handler=_workspace_start_session,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.startSession/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.startSession"),
            ),
            purpose=(
                "Use this as the normal first call for an agent running from a repo or local "
                "directory. It registers the session and, by default, creates or reuses one "
                "daemon-owned project and binding for the current workspace when none exists. "
                "For a global chat, declare global_session=true before an unbound ambient "
                "directory is bootstrapped. Pass project_id to select an existing project or "
                "omit it for discovery. Global startup never creates a directory binding and "
                "every later project-scoped call still needs its own explicit project_id."
                " An unbound directory sharing an existing binding's Git remote waits for "
                "explicit workspace.connect; the remote cannot select a directory or authorize "
                "automatic project creation. A nested Git boundary that excludes a saved "
                "ancestor binding also requires explicit connection, even without a remote."
            ),
            when_to_use=(
                "An agent starts work and needs the workspace-bound project_id.",
                "A bridge session needs compact setup guidance, UI paths, and next tools.",
            ),
            prerequisites=(
                "Let the bridge inject cwd, repo_fingerprint, git_remote_url, runtime, and "
                "client_session_id when possible.",
                "project_setup reports setup/update needs and the current attempt "
                "without launching "
                "or editing setup. Follow its shared guidance_ref before projectSetup.start.",
                "Existing workspace bindings and deliberate StackOS roots cannot become global.",
                "auto_bootstrap=false skips folder bootstrap but still records the session; "
                "workspace.resolve is read-only. Global startup ignores auto_bootstrap.",
            ),
            returns=(
                "A write envelope with project_id, workspace binding status, repo hints, "
                "candidate named workspaces/projects, UI paths, and next recommended "
                "toolbox calls.",
                "If auto-bootstrap created state, project_was_created and binding_was_created "
                "describe the side effects.",
            ),
            examples=(
                OperationExample(
                    title="Start current workspace session",
                    arguments={"cwd": "/Users/me/Sites/example"},
                ),
                OperationExample(
                    title="Select an existing project for a global task",
                    arguments={"global_session": True, "project_id": 1},
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
        OperationSpec(
            name="workspace.resolve",
            summary="Resolve current repo hints to an existing StackOS project binding.",
            input_model=WorkspaceResolveInput,
            output_model=WorkspaceResolutionOut,
            handler=_workspace_resolve,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.resolve/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.resolve"),
            ),
            purpose=(
                "Use this as the read-only first check. It never creates projects or bindings; "
                "a usable directory resolves by its exact or most specific containing binding, "
                "without crossing a nested .git checkout/worktree boundary, never by another "
                "root's fingerprint or shared Git remote. When unbound it returns project "
                "candidates and explicit connect/bootstrap next steps."
            ),
            when_to_use=(
                "An agent starts in a repository and needs to know whether StackOS already "
                "knows it.",
                "A caller needs candidate projects and setup guidance without mutating state.",
            ),
            returns=(
                "Existing binding and project_id when found.",
                "When unbound: needs_connect=true, candidate projects, repo hints, UI paths, "
                "candidate named workspaces, and workspace bootstrap/connect guidance.",
                "repo_hints.git_boundary_root is present only when a nested Git marker "
                "excluded an ancestor binding; compact responses retain it and the connect "
                "next step. It is diagnostic evidence, not project selection authority.",
            ),
            examples=(
                OperationExample(
                    title="Resolve workspace",
                    arguments={"cwd": "/Users/me/Sites/example"},
                ),
            ),
            mutating=False,
            grant_policy="direct-setup-read",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
        OperationSpec(
            name="workspace.bootstrap",
            summary="Ensure one project and daemon-owned binding for the current workspace.",
            input_model=WorkspaceBootstrapInput,
            output_model=WriteEnvelope[WorkspaceBootstrapOut],
            handler=_workspace_bootstrap,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.bootstrap/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.bootstrap"),
            ),
            purpose=(
                "Use this as the normal first-run agent path after workspace.resolve reports "
                "needs_connect=true. It is explicit and idempotent: repeat calls for the same "
                "workspace root/fingerprint return the existing binding instead of creating "
                "duplicates. If the workspace metadata cannot produce a reliable business "
                "project name, ask the operator for project_name or project_slug instead of "
                "creating a generic project. For desktop/global hosts with no reliable "
                "directory, pass project_id, project_name, project_slug, or "
                "workspace_alias explicitly to create/reuse a named workspace binding."
            ),
            when_to_use=(
                "The current repo/directory is unbound and the agent should create or reuse "
                "one project for it.",
                "The user wants StackOS setup to happen from MCP without visiting the UI first.",
            ),
            prerequisites=(
                "The bridge normally injects cwd, repo_fingerprint, git_remote_url, and "
                "last_known_root.",
                "Project identity is business/user-facing metadata. Do not use package or "
                "runtime directory names such as Resources, Contents, MacOS, StackOS.app, or "
                "Project as an inferred project name.",
                "When no cwd/repo_fingerprint/git_remote_url exists, do not use last-used "
                "or a global default. Let the agent choose an existing named workspace or "
                "ask for the project name. Use workspace.connect for existing projects and "
                "workspace.bootstrap for new named workspaces.",
                "Do not call project.create as a substitute for desktop/global workspace "
                "binding. A created project is not usable by the current agent session until "
                "workspace.bootstrap or workspace.connect binds the intended workspace alias.",
                "The agent bridge rejects caller-invented cwd/repo anchors when the host "
                "did not supply workspace identity; use workspace_alias/project identity "
                "for desktop/global sessions.",
                "Pass project_name or project_slug when the operator supplied a name or when "
                "the directory name is generic/ambiguous.",
                "Pass project_id/project_slug/project_name only when intentionally binding "
                "to a known project.",
                "Pass rebind_existing=true only when deliberately moving an existing "
                "workspace binding.",
            ),
            returns=(
                "A write envelope with project, binding, project_was_created, "
                "binding_was_created, repo hints, UI paths, and next tools.",
            ),
            examples=(
                OperationExample(
                    title="Bootstrap current workspace",
                    arguments={"cwd": "/Users/me/Sites/example"},
                ),
                OperationExample(
                    title="Bootstrap named desktop workspace",
                    arguments={
                        "project_name": "Acme",
                        "project_slug": "acme",
                        "workspace_alias": "acme",
                    },
                ),
                OperationExample(
                    title="Bootstrap into known project",
                    arguments={
                        "project_slug": "acme",
                        "cwd": "/Users/me/Sites/example",
                    },
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
        OperationSpec(
            name="workspace.connect",
            summary="Create/update a daemon-owned repo binding to a known project.",
            input_model=WorkspaceConnectInput,
            output_model=WriteEnvelope[WorkspaceBindingOut],
            handler=_workspace_connect,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.connect/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.connect"),
            ),
            purpose=(
                "Use this when the agent already knows the intended project id, slug, or "
                "exact name. "
                "For unbound first-run setup, workspace.bootstrap is usually simpler. Use "
                "this to bind a chosen folder or named desktop workspace to a deliberately "
                "selected existing project."
            ),
            when_to_use=(
                "The user intentionally chose an existing project.",
                "The agent needs to refresh binding metadata such as framework or root path.",
            ),
            prerequisites=(
                "Pass one of project_id, project_slug, or project_name when creating a "
                "new binding to a known project.",
                "For a no-directory desktop/global session, pass workspace_alias to reuse an "
                "existing named workspace. If the alias is new, also pass project_id, "
                "project_slug, or project_name so StackOS does not guess.",
                "Do not bind app package/runtime paths as workspaces.",
                "Pass repo_fingerprint directly, let the bridge inject it, or pass "
                "workspace_alias for an explicitly named no-directory binding.",
                "Pass rebind_existing=true only when intentionally moving an existing "
                "repo binding to a different project.",
                "A selected primary folder cannot move implicitly. Task worktrees use "
                "distinct directory bindings. Clear the primary reference in project setup "
                "before deliberately relocating its binding, then select it again.",
            ),
            returns=("A write envelope with the workspace binding.",),
            examples=(
                OperationExample(
                    title="Connect by project slug",
                    arguments={"project_slug": "acme", "repo_fingerprint": "path:abc123"},
                ),
                OperationExample(
                    title="Connect named desktop workspace",
                    arguments={"workspace_alias": "acme", "project_slug": "acme"},
                ),
                OperationExample(
                    title="Reuse existing named desktop workspace",
                    arguments={"workspace_alias": "acme"},
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
        OperationSpec(
            name="workspace.listBindings",
            summary="List daemon-owned workspace bindings.",
            input_model=WorkspaceListBindingsInput,
            output_model=WorkspaceBindingListOut,
            handler=_workspace_list_bindings,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.listBindings/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.listBindings"),
            ),
            purpose=(
                "Use this read-only setup diagnostic before or after binding to understand "
                "which workspace roots/fingerprints StackOS already knows."
            ),
            when_to_use=(
                "workspace.resolve is unbound and the agent wants to inspect existing bindings.",
                "A binding conflict needs diagnosis.",
            ),
            returns=(
                "Workspace binding rows with project id, repo fingerprint, remote, and root path.",
            ),
            examples=(OperationExample(title="List bindings", arguments={}),),
            mutating=False,
            grant_policy="direct-setup-read",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
        OperationSpec(
            name="workspace.updateProfile",
            summary="Patch durable framework and content-model hints for a workspace binding.",
            input_model=WorkspaceUpdateProfileInput,
            output_model=WriteEnvelope[WorkspaceBindingOut],
            handler=_workspace_update_profile,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(
                    enabled=True,
                    path="/api/v1/operations/workspace.updateProfile/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call workspace.updateProfile"),
            ),
            purpose=(
                "Use this after an agent inspects the repository and wants future agents to "
                "receive durable project adaptation hints. Missing profile fields are not "
                "setup blockers; they tell agents what local stack/content context still "
                "needs to be recorded."
            ),
            when_to_use=(
                "workspace.startSession setup_state reports missing framework or "
                "content_model_json.",
                "A project-local audit identified stack, content model, or workflow hints "
                "that should persist across agent sessions.",
            ),
            prerequisites=(
                "Call workspace.startSession or workspace.listBindings to identify the binding_id.",
                "Only store non-secret project guidance such as framework names, data model "
                "shape, docs to read, or workflow notes.",
            ),
            returns=("A write envelope with the updated workspace binding.",),
            examples=(
                OperationExample(
                    title="Record repo profile hints",
                    arguments={
                        "binding_id": 1,
                        "project_id": 1,
                        "framework": "vue",
                        "content_model_json": {
                            "primary_runtime": "StackOS daemon",
                            "ui": "Vue/Vite",
                        },
                    },
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
            secret_policy="no-secret-output",
            server_access=ServerAccessPolicy(mode="standalone_only"),
        ),
    ]


__all__ = ["operation_specs"]
