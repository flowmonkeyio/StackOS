"""One-brain declarative server access policy for StackOS operations.

Every registered ``OperationSpec`` has an explicit ``ServerAccessPolicy`` (either
declared directly on ``OperationSpec.server_access`` or resolved from the
canonical table in this module). REST perimeter admission
(``stackos/api/project_access.py``), REST call guards
(``stackos/api/operations.py``), dispatcher preflight
(``stackos/operations/dispatcher.py``), persisted project ownership
(``stackos/repositories/project_access.py``), and context-aware call grants
(``stackos/mcp/permissions.py``) all delegate to ``OperationAccessEvaluator`` so
no adapter can drift out of sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from stackos.mcp.errors import ToolNotGrantedError
from stackos.repositories.base import NotFoundError, ValidationError

if TYPE_CHECKING:
    from sqlmodel import Session

    from stackos.config import Settings
    from stackos.db.models import Run
    from stackos.execution_context import ExecutionContext
    from stackos.operations.registry import OperationRegistry

ServerAccessMode = Literal[
    "public_contract",
    "project_discovery",
    "project_scoped",
    "direct_owner_only",
    "runtime_shared",
    "runtime_exchange",
    "account_scoped",
    "standalone_only",
]


@dataclass(frozen=True)
class ServerAccessPolicy:
    """Declarative server-mode access contract for one StackOS operation."""

    mode: ServerAccessMode
    forbid_run_token: bool = False
    forbid_argument_keys: tuple[str, ...] = ()
    require_direct_rest: bool = False
    require_connection_id: bool = False
    forbid_repo_root: bool = False
    forbid_idempotency_and_etag: bool = False
    allow_backup_structured_error: bool = False
    preflight_plugin_activation: bool = False
    local_runtime_connection: bool = False
    server_only_direct_owner: bool = False
    direct_owner_subject: str | None = None


PUBLIC_CONTRACT_OPERATIONS: frozenset[str] = frozenset(
    {
        "operation.describe",
        "operation.list",
        "schema.get",
        "workflowTemplate.authoringGuide",
    }
)

PROJECT_DISCOVERY_OPERATIONS: frozenset[str] = frozenset(
    {
        "project.create",
        "project.get",
        "project.list",
        "project.portfolio",
    }
)

PLUGIN_ACTIVATION_OPERATIONS: frozenset[str] = frozenset(
    {
        "plugin.disable",
        "plugin.enable",
    }
)

PROJECT_PREPARATION_OPERATIONS: frozenset[str] = frozenset(
    {
        "action.execute",
        "action.run",
        "action.validate",
        "runPlan.claimStep",
        "runPlan.create",
        "runPlan.recordStep",
        "runPlan.start",
        "runPlan.update",
        "runPlan.validate",
        "tracker.createTask",
        "tracker.createTicket",
        "tracker.linkRunPlan",
        "tracker.patch",
        "tracker.updateTask",
        "tracker.updateTicket",
        "workflowExtension.upsert",
        "workflowExtension.validate",
        "workflowTemplate.validate",
    }
)

DIRECT_OWNER_CONNECTION_OPERATIONS: frozenset[str] = frozenset(
    {
        "localRuntime.authorize",
        "localRuntime.list",
        "localRuntime.reconcile",
    }
)

RUNTIME_SHARED_OPERATIONS: frozenset[str] = frozenset(
    {
        "localRuntime.revoke",
        "localRuntime.status",
    }
)

RUNTIME_EXCHANGE_OPERATIONS: frozenset[str] = frozenset(
    {
        "localRuntime.poll",
        "localRuntime.report",
    }
)

LOCAL_RUNTIME_CONNECTION_OPERATIONS: frozenset[str] = (
    DIRECT_OWNER_CONNECTION_OPERATIONS | RUNTIME_SHARED_OPERATIONS | RUNTIME_EXCHANGE_OPERATIONS
)

ACCOUNT_DIRECT_SETUP_OPERATIONS: frozenset[str] = frozenset(
    {
        "account.create",
        "account.get",
        "account.revoke",
        "account.start",
        "account.update",
        "connection.attach",
        "connection.detach",
    }
)

ACCOUNT_SCOPED_OPERATIONS: frozenset[str] = ACCOUNT_DIRECT_SETUP_OPERATIONS | frozenset(
    {
        "account.list",
        "account.test",
        "connection.list",
    }
)

PROJECT_SCOPED_OPERATIONS: frozenset[str] = PROJECT_PREPARATION_OPERATIONS | frozenset(
    {
        "action.describe",
        "action.list",
        "actionCall.download",
        "actionCall.get",
        "actionCall.items",
        "actionCall.query",
        "agentPreset.describe",
        "agentPreset.list",
        "agentPreset.resolveForWorkflow",
        "artifact.archive",
        "artifact.create",
        "artifact.download",
        "artifact.get",
        "artifact.query",
        "artifact.read",
        "artifact.supersede",
        "artifact.update",
        "artifact.upload",
        "browser.profile.create",
        "browser.profile.list",
        "browser.runtime.status",
        "browser.session.list",
        "browser.session.start",
        "browser.session.status",
        "browser.session.stop",
        "capability.list",
        "catalog.describe",
        "catalog.list",
        "context.query",
        "context.snapshot",
        "context.timeline",
        "decision.query",
        "decision.record",
        "experiment.create",
        "experiment.query",
        "experiment.recordDecision",
        "experiment.recordObservation",
        "integration.list",
        "learning.create",
        "learning.query",
        "learning.update",
        "plugin.list",
        "provider.list",
        "readiness.check",
        "resource.get",
        "resource.query",
        "resource.upsert",
        "run.abort",
        "run.children",
        "run.cost",
        "run.get",
        "run.list",
        "run.listStepCalls",
        "run.listSteps",
        "runPlan.abort",
        "runPlan.checkConsistency",
        "runPlan.get",
        "runPlan.getStep",
        "runPlan.list",
        "schedule.list",
        "schedule.remove",
        "schedule.runs",
        "schedule.set",
        "schedule.toggle",
        "secret.set",
        "skillPreset.describe",
        "skillPreset.list",
        "skillPreset.resolveForWorkflow",
        "toolProfile.resolve",
        "tracker.agentStats",
        "tracker.blockers",
        "tracker.brief",
        "tracker.changed",
        "tracker.get",
        "tracker.history",
        "tracker.next",
        "tracker.placeTask",
        "tracker.rejectTask",
        "tracker.reorderTask",
        "tracker.search",
        "tracker.status",
        "tracker.taskActivity",
        "tracker.taskResults",
        "tracker.ticketCounts",
        "tracker.updateTaskPriority",
        "tracker.why",
        "workflowExtension.get",
        "workflowExtension.list",
        "workflowTemplate.describe",
        "workflowTemplate.list",
    }
)

BACKUP_STANDALONE_OPERATIONS: frozenset[str] = frozenset(
    {
        "backup.configure",
        "backup.create",
        "backup.status",
    }
)

_STANDALONE_ONLY_OPERATIONS: frozenset[str] = frozenset(
    {
        "account.application.status",
        "account.authorization.cancel",
        "account.authorization.status",
        "account.authorization.submit",
        "account.session.connect",
        "account.session.disconnect",
        "account.session.status",
        "actionCall.cancel",
        "actionCall.pause",
        "actionCall.resume",
        "actionCall.retry",
        "agentRequest.claim",
        "agentRequest.complete",
        "agentRequest.create",
        "agentRequest.get",
        "agentRequest.ignore",
        "agentRequest.linkRunPlan",
        "agentRequest.list",
        "agentRequest.prepareRunPlan",
        "agentRequest.release",
        "auth.callback",
        "budget.list",
        "budget.queryProject",
        "budget.set",
        "budget.update",
        "capability.describe",
        "communication.reply",
        "communication.send",
        "communication.sendBatch",
        "communicationContact.list",
        "communicationContact.upsert",
        "communicationContext.query",
        "communicationMembership.list",
        "communicationMembership.upsert",
        "communicationProfile.accountUsage",
        "communicationProfile.get",
        "communicationProfile.list",
        "communicationProfile.upsert",
        "communicationRoute.list",
        "communicationRoute.upsert",
        "communicationSurface.list",
        "communicationSurface.upsert",
        "communicationTarget.list",
        "communicationTarget.resolve",
        "communicationTarget.upsert",
        "cost.queryAll",
        "cost.queryProject",
        "executionContext.artifact.list",
        "executionContext.artifact.read",
        "executionContext.create",
        "executionContext.discover",
        "executionContext.get",
        "executionContext.link",
        "executionContext.list",
        "executionContext.resolve",
        "executionContext.unlink",
        "executionContext.update",
        "finance.evidence.read",
        "finance.query",
        "finance.record.commit",
        "finance.record.get",
        "finance.record.preview",
        "finance.report.render",
        "finance.status",
        "guide.gettingStarted",
        "hostMcp.addAccount",
        "hostMcp.adoptAccount",
        "hostMcp.cancelAccountEnrollment",
        "hostMcp.completeAccountEnrollment",
        "hostMcp.listAccounts",
        "hostMcp.refreshAccount",
        "hostMcp.selectAccount",
        "hostMcp.status",
        "hostMcp.subscriptions",
        "ingressEndpoint.configure",
        "ingressEndpoint.confirmManualUpdate",
        "ingressEndpoint.refresh",
        "ingressEndpoint.routes",
        "ingressEndpoint.status",
        "ingressEndpoint.sync",
        "localAgentChat.createMessage",
        "maintenance.finishUpgrade",
        "maintenance.prepareUpgrade",
        "maintenance.upgradeStatus",
        "meta.enums",
        "pattern.delete",
        "pattern.get",
        "pattern.list",
        "pattern.upsert",
        "project.delete",
        "project.move",
        "project.reconcileFileOwnership",
        "project.update",
        "projectAgent.create",
        "projectAgent.get",
        "projectAgent.list",
        "projectAgent.update",
        "projectSetup.answer",
        "projectSetup.cancel",
        "projectSetup.continue",
        "projectSetup.get",
        "projectSetup.report",
        "projectSetup.setReminders",
        "projectSetup.start",
        "provider.describe",
        "run.finish",
        "run.heartbeat",
        "run.insertStep",
        "run.ownerAcquire",
        "run.ownerCheckpoint",
        "run.ownerConsume",
        "run.ownerGet",
        "run.ownerReassign",
        "run.ownerRecordAttempt",
        "run.ownerResolve",
        "run.ownerStop",
        "run.recordStepCall",
        "run.start",
        "runPlan.recover",
        "runPlan.reopen",
        "sitemap.fetch",
        "tracker.activeTasks",
        "tracker.activeTasksAll",
        "tracker.agentStatsAll",
        "tracker.configureDelivery",
        "tracker.deliveryCapacity",
        "tracker.execute",
        "tracker.pick",
        "tracker.release",
        "tracker.reopen",
        "tracker.setDeliveryCapacity",
        "tracker.ticketCountsAll",
        "tracker.verify",
        "workflowExtension.delete",
        "workflowTemplate.fork",
        "workflowTemplate.save",
        "workspace.bootstrap",
        "workspace.connect",
        "workspace.listBindings",
        "workspace.resolve",
        "workspace.startSession",
        "workspace.updateProfile",
    }
)

_DEFAULT_STANDALONE_POLICY = ServerAccessPolicy(mode="standalone_only")


def _build_policy_table() -> dict[str, ServerAccessPolicy]:
    table: dict[str, ServerAccessPolicy] = {}

    def register(names: frozenset[str], policy: ServerAccessPolicy) -> None:
        for name in names:
            if name in table:
                raise RuntimeError(f"duplicate server access policy for operation {name!r}")
            table[name] = policy

    register(PUBLIC_CONTRACT_OPERATIONS, ServerAccessPolicy(mode="public_contract"))
    register(
        PROJECT_DISCOVERY_OPERATIONS - {"project.create"},
        ServerAccessPolicy(mode="project_discovery"),
    )
    register(
        frozenset({"project.create"}),
        ServerAccessPolicy(mode="project_discovery", forbid_run_token=True),
    )
    register(
        PROJECT_SCOPED_OPERATIONS,
        ServerAccessPolicy(mode="project_scoped", forbid_repo_root=True),
    )
    register(
        frozenset({"plugin.enable"}),
        ServerAccessPolicy(
            mode="direct_owner_only",
            forbid_run_token=True,
            forbid_argument_keys=("config_json",),
            require_direct_rest=True,
            forbid_repo_root=True,
            preflight_plugin_activation=True,
            direct_owner_subject="plugin activation",
        ),
    )
    register(
        frozenset({"plugin.disable"}),
        ServerAccessPolicy(
            mode="direct_owner_only",
            forbid_run_token=True,
            require_direct_rest=True,
            forbid_repo_root=True,
            preflight_plugin_activation=True,
            direct_owner_subject="plugin activation",
        ),
    )
    register(
        frozenset({"tracker.updateTaskContent"}),
        ServerAccessPolicy(
            mode="direct_owner_only",
            forbid_run_token=True,
            require_direct_rest=True,
            server_only_direct_owner=True,
            direct_owner_subject="task content",
        ),
    )
    register(
        frozenset({"tracker.startDelivery"}),
        ServerAccessPolicy(
            mode="direct_owner_only",
            forbid_run_token=True,
            require_direct_rest=True,
            require_connection_id=True,
        ),
    )
    register(
        DIRECT_OWNER_CONNECTION_OPERATIONS,
        ServerAccessPolicy(
            mode="direct_owner_only",
            forbid_run_token=True,
            require_direct_rest=True,
            forbid_idempotency_and_etag=True,
            local_runtime_connection=True,
        ),
    )
    register(
        RUNTIME_SHARED_OPERATIONS,
        ServerAccessPolicy(
            mode="runtime_shared",
            forbid_run_token=True,
            require_direct_rest=True,
            forbid_idempotency_and_etag=True,
            local_runtime_connection=True,
        ),
    )
    register(
        RUNTIME_EXCHANGE_OPERATIONS,
        ServerAccessPolicy(
            mode="runtime_exchange",
            forbid_run_token=True,
            require_direct_rest=True,
            forbid_idempotency_and_etag=True,
            local_runtime_connection=True,
        ),
    )
    register(
        frozenset({"desktop.availability"}),
        ServerAccessPolicy(
            mode="runtime_exchange",
            forbid_run_token=True,
            require_direct_rest=True,
            forbid_idempotency_and_etag=True,
        ),
    )
    register(
        ACCOUNT_SCOPED_OPERATIONS - ACCOUNT_DIRECT_SETUP_OPERATIONS,
        ServerAccessPolicy(mode="account_scoped"),
    )
    register(
        ACCOUNT_DIRECT_SETUP_OPERATIONS,
        ServerAccessPolicy(
            mode="account_scoped",
            forbid_run_token=True,
            require_direct_rest=True,
        ),
    )
    register(
        BACKUP_STANDALONE_OPERATIONS,
        ServerAccessPolicy(mode="standalone_only", allow_backup_structured_error=True),
    )
    register(_STANDALONE_ONLY_OPERATIONS, _DEFAULT_STANDALONE_POLICY)
    return table


SERVER_ACCESS_POLICIES: dict[str, ServerAccessPolicy] = _build_policy_table()


def resolve_server_access_policy(name: str) -> ServerAccessPolicy:
    """Resolve the canonical server policy for ``name`` (fail-closed if unknown)."""
    return SERVER_ACCESS_POLICIES.get(name, _DEFAULT_STANDALONE_POLICY)


def validate_registry_server_access_policies(registry: OperationRegistry) -> None:
    """Verify every registered operation declares an explicit inline server access policy."""
    registered = {spec.name: spec for spec in registry.all()}
    missing = sorted(name for name, spec in registered.items() if spec.server_access is None)
    if missing:
        raise RuntimeError(
            "registered operations missing explicit ServerAccessPolicy: " + ", ".join(missing)
        )
    stale = sorted(set(SERVER_ACCESS_POLICIES) - set(registered))
    if stale:
        raise RuntimeError(
            "ServerAccessPolicy table contains unregistered operations: " + ", ".join(stale)
        )
    missing_from_table = sorted(set(registered) - set(SERVER_ACCESS_POLICIES))
    if missing_from_table:
        raise RuntimeError(
            "ServerAccessPolicy table missing registered operations: "
            + ", ".join(missing_from_table)
        )
    mismatched = sorted(
        name
        for name, spec in registered.items()
        if spec.server_access != SERVER_ACCESS_POLICIES[name]
    )
    if mismatched:
        raise RuntimeError(
            "inline ServerAccessPolicy differs from SERVER_ACCESS_POLICIES: "
            + ", ".join(mismatched)
        )


def _model_to_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return dict(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return dict(value)
    return {}


class OperationAccessEvaluator:
    """Single evaluator enforcing declarative ``ServerAccessPolicy`` across adapters."""

    def __init__(self, registry: OperationRegistry | None = None) -> None:
        self._registry = registry

    def policy_for(self, name: str) -> ServerAccessPolicy:
        if self._registry is not None:
            try:
                spec = self._registry.get(name)
                return spec.effective_server_access
            except NotFoundError:
                return _DEFAULT_STANDALONE_POLICY
        return resolve_server_access_policy(name)

    def admit_http_operation(
        self,
        name: str,
        *,
        auth_scope: str | None,
        settings: Settings,
    ) -> None:
        """Enforce server REST admission for ``POST /api/v1/operations/{name}/call``."""
        from fastapi import HTTPException

        if self._registry is not None:
            try:
                spec = self._registry.get(name, surface="rest")
            except NotFoundError:
                raise HTTPException(403, {"code": "owner_boundary_required"}) from None
            policy = spec.effective_server_access
        else:
            policy = resolve_server_access_policy(name)

        if policy.allow_backup_structured_error:
            from stackos.backups.models import BackupError, require_standalone_backup

            try:
                require_standalone_backup(settings)
            except BackupError as exc:
                raise HTTPException(403, exc.as_dict()) from exc
        if policy.mode == "standalone_only":
            raise HTTPException(403, {"code": "owner_boundary_required"})
        if auth_scope == "local-runtime":
            if policy.mode not in {"runtime_shared", "runtime_exchange"}:
                raise HTTPException(403, {"code": "runtime_scope_denied"})
            return
        if policy.mode == "runtime_exchange":
            raise HTTPException(403, {"code": "owner_boundary_required"})

    def check_forbidden_arguments(
        self,
        name: str,
        arguments: Any,
        *,
        auth_scope: str | None = None,
        is_server_principal: bool = False,
    ) -> None:
        """Enforce declarative ``forbid_argument_keys`` (e.g. ``plugin.enable`` ``config_json``)."""
        policy = self.policy_for(name)
        if not policy.forbid_argument_keys:
            return
        is_ui_scope = isinstance(auth_scope, str) and auth_scope.startswith("ui-")
        is_verified_user = is_server_principal or auth_scope == "verified-user"
        if not is_ui_scope and not is_verified_user:
            return
        if arguments is None:
            if is_verified_user:
                raise ToolNotGrantedError(
                    "verified user plugin enablement requires validated arguments without "
                    "config_json"
                )
            return
        if isinstance(arguments, dict):
            forbidden = [key for key in policy.forbid_argument_keys if key in arguments]
        else:
            model_fields_set = getattr(arguments, "model_fields_set", None)
            if isinstance(model_fields_set, set | frozenset):
                forbidden = [
                    key
                    for key in policy.forbid_argument_keys
                    if key in model_fields_set or getattr(arguments, key, None) is not None
                ]
            else:
                if is_verified_user:
                    raise ToolNotGrantedError(
                        "verified user plugin enablement requires validated arguments without "
                        "config_json"
                    )
                return
        if not forbidden:
            return
        if is_ui_scope:
            raise ToolNotGrantedError(
                "UI plugin enablement cannot change plugin configuration",
                data={"operation": name, "auth_scope": auth_scope},
            )
        raise ToolNotGrantedError(
            "verified user plugin enablement cannot change plugin configuration",
            data={"operation": name, "auth_scope": auth_scope},
        )

    def preflight_raw_arguments(
        self,
        name: str,
        raw_arguments: dict[str, Any],
        *,
        session_or_ctx: Session | ExecutionContext,
        settings: Settings | None,
    ) -> None:
        """Fail closed before Pydantic validation on server direct-owner plugin activation."""
        from stackos.execution_context import resolve_session_and_context
        from stackos.repositories.project_access import server_environment_id, user_principal

        policy = self.policy_for(name)
        if not policy.preflight_plugin_activation:
            return
        db_session, _ctx = resolve_session_and_context(session_or_ctx)
        if not (
            (settings is not None and settings.process_role == "server")
            or db_session.info.get("user_principal") is not None
            or server_environment_id(session_or_ctx) is not None
        ):
            return
        if settings is not None and settings.process_role == "server":
            db_session.info["server_environment_id"] = settings.environment_id
        if user_principal(session_or_ctx) is None:
            raise ToolNotGrantedError("server operations require a verified user principal")
        if db_session.info.get("local_runtime_connection_id") is not None:
            raise ToolNotGrantedError("computer credential cannot access this operation")
        if policy.forbid_run_token and raw_arguments.get("run_token") is not None:
            subject = policy.direct_owner_subject or name
            raise ToolNotGrantedError(
                f"{subject} requires direct verified owner authority without a run token"
            )
        if raw_arguments.get("project_id") is None:
            raise ToolNotGrantedError("an owned project scope is required")
        if isinstance(raw_arguments.get("project_id"), bool):
            raise ValidationError("invalid project or child identifier")

    def authorize_operation_scope(
        self,
        session_or_ctx: Session | ExecutionContext,
        name: str,
        values: dict[str, Any],
        *,
        run: Run | None = None,
    ) -> int | None:
        """Authorize server principal and persisted ownership using ``ServerAccessPolicy``."""
        from stackos.execution_context import resolve_session_and_context
        from stackos.repositories.project_access import (
            _authorize_setup_refs,
            _identifier,
            authorize_project_refs,
            is_system_maintenance,
            require_project,
            user_principal,
        )

        session, ctx = resolve_session_and_context(session_or_ctx)
        if is_system_maintenance(session_or_ctx):
            raise ToolNotGrantedError("system maintenance context cannot invoke operations")
        if ctx is not None and ctx.actor.kind in {"webhook_ingress", "public_auth"}:
            raise ToolNotGrantedError(f"{ctx.actor.kind} context cannot invoke operations")
        if user_principal(session_or_ctx) is None:
            return None

        policy = self.policy_for(name)
        runtime_id = (
            ctx.actor.connection_id
            if ctx is not None
            else session.info.get("local_runtime_connection_id")
        )
        if runtime_id is not None and policy.mode not in {"runtime_shared", "runtime_exchange"}:
            raise ToolNotGrantedError("computer credential cannot access this operation")
        if policy.mode == "runtime_exchange" and runtime_id is None:
            raise ToolNotGrantedError("operation requires bound local runtime authority")
        if policy.mode == "standalone_only":
            raise ToolNotGrantedError("operation requires an adapted owner boundary")
        if policy.mode == "public_contract":
            return None

        if policy.mode == "account_scoped":
            project_id = values.get("project_id")
            for field in ("project_id", "attach_project_id"):
                if values.get(field) is not None:
                    require_project(session_or_ctx, values[field])
            if run is not None:
                return authorize_project_refs(session_or_ctx, values, run=run)
            return project_id if isinstance(project_id, int) else None

        if policy.local_runtime_connection:
            from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

            if policy.forbid_run_token and (run is not None or values.get("run_token") is not None):
                raise ToolNotGrantedError(
                    "computer setup requires direct verified owner authority without a run token"
                )
            project_id = _identifier(values.get("project_id"))
            require_project(session_or_ctx, project_id)
            if values.get("connection_id") is not None:
                LocalRuntimeConnectionRepository(session_or_ctx).owned(
                    project_id, values["connection_id"]
                )
            return project_id

        if policy.require_connection_id:
            from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

            if policy.forbid_run_token and (run is not None or values.get("run_token") is not None):
                subject = policy.direct_owner_subject or name
                raise ToolNotGrantedError(
                    f"{subject} requires direct verified owner authority without a run token"
                )
            project_id = _identifier(values.get("project_id"))
            if not values.get("connection_id"):
                raise ToolNotGrantedError("server delivery requires an owned connected computer")
            LocalRuntimeConnectionRepository(session_or_ctx).owned(
                project_id, values["connection_id"]
            )
            return authorize_project_refs(
                session_or_ctx,
                {k: v for k, v in values.items() if k != "connection_id"},
                run=run,
            )

        if policy.preflight_plugin_activation:
            if policy.forbid_run_token and (run is not None or values.get("run_token") is not None):
                subject = policy.direct_owner_subject or name
                raise ToolNotGrantedError(
                    f"{subject} requires direct verified owner authority without a run token"
                )
            project_id = authorize_project_refs(session_or_ctx, values)
            if policy.forbid_repo_root and values.get("repo_root") is not None:
                raise ToolNotGrantedError("repo_root is local-only; use the server project catalog")
            return project_id

        if policy.mode == "project_discovery":
            if policy.forbid_run_token and (run is not None or values.get("run_token") is not None):
                raise ToolNotGrantedError(
                    "project creation requires direct setup without a run token"
                )
            if values.get("project_id") is not None:
                require_project(session_or_ctx, values["project_id"])
            selected_project = None
            if values.get("id_or_slug") is not None:
                from stackos.repositories.projects import ProjectRepository

                selected_project = ProjectRepository(session_or_ctx).get(values["id_or_slug"]).id
                if (
                    values.get("project_id") is not None
                    and selected_project != values["project_id"]
                ):
                    raise NotFoundError("project or child not found")
            if run is not None:
                project_id = authorize_project_refs(
                    session_or_ctx, {"project_id": values.get("project_id")}, run=run
                )
                if selected_project is not None and selected_project != project_id:
                    raise NotFoundError("project or child not found")
                return project_id
            return None

        if policy.forbid_run_token and (run is not None or values.get("run_token") is not None):
            subject = policy.direct_owner_subject or name
            raise ToolNotGrantedError(
                f"{subject} requires direct verified owner authority without a run token"
            )
        project_id = authorize_project_refs(session_or_ctx, values, run=run)
        if policy.forbid_repo_root and values.get("repo_root") is not None:
            raise ToolNotGrantedError("repo_root is local-only; use the server project catalog")
        _authorize_setup_refs(session_or_ctx, name, values, project_id)
        return project_id

    def authorize_call_context(
        self,
        name: str,
        ctx: Any,
        parsed_arguments: Any | None = None,
    ) -> bool:
        """Enforce server direct/runtime/account-setup context invariants in ``check_call_grant``.

        Returns ``True`` when this policy fully authorizes the call without
        falling through to the standalone skill-grant matrix, and ``False`` when
        standard skill/run-plan grants must still be evaluated.
        """
        from stackos.repositories.project_access import user_principal

        policy = self.policy_for(name)
        settings = ctx.extras.get("settings")
        surface = ctx.extras.get("surface")
        auth_scope = ctx.extras.get("auth_scope")

        if policy.local_runtime_connection:
            arguments = _model_to_dict(parsed_arguments)
            if (
                ctx.principal is None
                or settings is None
                or settings.process_role != "server"
                or surface != "rest"
                or auth_scope not in {"verified-user", "local-runtime"}
                or (
                    auth_scope == "local-runtime"
                    and policy.mode not in {"runtime_shared", "runtime_exchange"}
                )
                or (policy.mode == "runtime_exchange" and auth_scope != "local-runtime")
                or ctx.run_token is not None
                or getattr(ctx, "run", None) is not None
                or (
                    policy.forbid_idempotency_and_etag
                    and (
                        arguments.get("idempotency_key") is not None
                        or arguments.get("expected_etag") is not None
                    )
                )
            ):
                raise ToolNotGrantedError("computer setup requires direct verified owner authority")
            return True

        if policy.server_only_direct_owner:
            from stackos.mcp.context import context_target

            principal = user_principal(context_target(ctx))
            if (
                principal is None
                or ctx.principal != principal
                or settings is None
                or settings.process_role != "server"
                or settings.environment_id != principal.environment_id
                or surface != "rest"
                or auth_scope != "verified-user"
                or ctx.run_token is not None
                or getattr(ctx, "run", None) is not None
                or ctx.session.info.get("local_runtime_connection_id") is not None
            ):
                subject = policy.direct_owner_subject or name
                raise ToolNotGrantedError(f"{subject} requires direct verified owner authority")
            self.check_forbidden_arguments(
                name,
                parsed_arguments,
                auth_scope=auth_scope,
                is_server_principal=True,
            )
            return True

        if ctx.principal is None:
            return False

        if policy.mode == "standalone_only":
            raise ToolNotGrantedError("operation requires an adapted owner boundary")

        if policy.mode == "direct_owner_only":
            from stackos.mcp.context import context_target

            principal = user_principal(context_target(ctx))
            if (
                principal is None
                or ctx.principal != principal
                or settings is None
                or settings.process_role != "server"
                or settings.environment_id != principal.environment_id
                or surface != "rest"
                or auth_scope != "verified-user"
                or ctx.run_token is not None
                or getattr(ctx, "run", None) is not None
                or ctx.session.info.get("local_runtime_connection_id") is not None
            ):
                subject = policy.direct_owner_subject or name
                raise ToolNotGrantedError(f"{subject} requires direct verified owner authority")
            self.check_forbidden_arguments(
                name,
                parsed_arguments,
                auth_scope=auth_scope,
                is_server_principal=True,
            )
            return True

        if policy.mode == "account_scoped" and policy.require_direct_rest:
            if surface != "rest" or auth_scope != "verified-user" or ctx.run_token is not None:
                raise ToolNotGrantedError("Account setup requires direct verified owner authority")
            return True

        return False


__all__ = [
    "ACCOUNT_DIRECT_SETUP_OPERATIONS",
    "ACCOUNT_SCOPED_OPERATIONS",
    "BACKUP_STANDALONE_OPERATIONS",
    "DIRECT_OWNER_CONNECTION_OPERATIONS",
    "LOCAL_RUNTIME_CONNECTION_OPERATIONS",
    "PLUGIN_ACTIVATION_OPERATIONS",
    "PROJECT_DISCOVERY_OPERATIONS",
    "PROJECT_PREPARATION_OPERATIONS",
    "PROJECT_SCOPED_OPERATIONS",
    "PUBLIC_CONTRACT_OPERATIONS",
    "RUNTIME_EXCHANGE_OPERATIONS",
    "RUNTIME_SHARED_OPERATIONS",
    "SERVER_ACCESS_POLICIES",
    "OperationAccessEvaluator",
    "ServerAccessMode",
    "ServerAccessPolicy",
    "resolve_server_access_policy",
    "validate_registry_server_access_policies",
]
