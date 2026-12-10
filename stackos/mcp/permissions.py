"""MCP tool-grant matrix for StackOS core tools.

The matrix is the security boundary for MCP calls: every MCP
tool call resolves to a skill name (via the ``run_token`` ↔
``runs.client_session_id`` lookup), then this module checks the tool
against the skill's allow-list.

The matrix keeps two different agent pathways explicit:

- ``__system__`` — the bootstrap/configuration grant used before a run token
  exists. It can create/select projects, inspect catalogs, start run plans, and
  maintain project setup such as schedules and budgets. It must not execute
  workflow work: resource/artifact writes, memory writes, decision writes, and
  external actions require a run-plan step grant.
- ``__test__`` — a reserved full-grant sentinel for tests that bind it
  explicitly. Unmatched tokens never resolve to it.
Run-plan controller grants are dynamic: the stored run plan defines which
generic tools an agent may use for the active step.
"""

from __future__ import annotations

from typing import Any, NoReturn

from sqlmodel import Session, col, select

from stackos.db.models import (
    AgentRequest,
    ResourceRecord,
    Run,
    RunPlan,
    RunPlanStatus,
    RunPlanStep,
    RunPlanStepStatus,
    RunStatus,
)
from stackos.mcp.errors import ToolNotGrantedError
from stackos.workflows.run_plan_grants import (
    RUN_PLAN_GRANTABLE_TOOL_NAMES,
    RUN_PLAN_OWNER_TOOL_NAMES,
    RunPlanMcpToolGrant,
    parse_run_plan_mcp_tool_grants,
)

# ---------------------------------------------------------------------------
# Sentinel skill names.
# ---------------------------------------------------------------------------


SYSTEM_SKILL = "__system__"
TEST_SKILL = "__test__"
INVALID_SKILL = "__invalid__"
RUN_PLAN_CONTROLLER_SKILL = "stackos/run-plan-controller"

_DEFAULT_CONTEXT_SOURCES: tuple[str, ...] = ("runs", "learnings", "experiments", "decisions")
_SAFE_CONTEXT_FIELDS: dict[str, frozenset[str]] = {
    "runs": frozenset({"kind", "status", "last_step", "metadata_json"}),
    "events": frozenset({"event_type", "title", "summary", "tags", "metadata_json"}),
    "index": frozenset(
        {"source_type", "source_id", "title", "summary", "domain", "status", "tags"}
    ),
    "snapshots": frozenset({"name", "query_json", "selected_sources_json", "summary_json"}),
    "learnings": frozenset({"statement", "domain", "confidence", "status", "review_state", "tags"}),
    "experiments": frozenset(
        {"name", "domain", "hypothesis", "status", "metric_targets_json", "variants"}
    ),
    "decisions": frozenset({"title", "decision", "rationale", "status", "tags"}),
    "metrics": frozenset({"metric_key", "metric_value", "dimensions_json", "captured_at"}),
}


# ---------------------------------------------------------------------------
# Tool-grant matrix.
# ---------------------------------------------------------------------------


_SYSTEM_TOOLS: frozenset[str] = frozenset(
    {
        "pattern.list",
        "pattern.get",
        "pattern.upsert",
        "pattern.delete",
        "action.describe",
        "action.list",
        "action.run",
        "action.validate",
        "actionCall.get",
        "actionCall.query",
        "actionCall.items",
        "actionCall.pause",
        "actionCall.resume",
        "actionCall.retry",
        "actionCall.cancel",
        "tracker.ticketCounts",
        "tracker.ticketCountsAll",
        "tracker.agentStats",
        "tracker.agentStatsAll",
        "tracker.activeTasks",
        "tracker.activeTasksAll",
        "project.portfolio",
        "projectSetup.get",
        "projectSetup.start",
        "projectSetup.report",
        "integration.list",
        "agentPreset.describe",
        "agentPreset.list",
        "agentPreset.resolveForWorkflow",
        "skillPreset.describe",
        "skillPreset.list",
        "skillPreset.resolveForWorkflow",
        "agentRequest.claim",
        "agentRequest.complete",
        "agentRequest.get",
        "agentRequest.ignore",
        "agentRequest.linkRunPlan",
        "agentRequest.list",
        "agentRequest.prepareRunPlan",
        "agentRequest.release",
        "artifact.get",
        "artifact.query",
        "artifact.read",
        "artifact.download",
        "actionCall.download",
        "account.list",
        "account.application.status",
        "account.session.status",
        "account.session.connect",
        "account.session.disconnect",
        "account.test",
        "connection.list",
        "browser.profile.create",
        "browser.profile.list",
        "browser.runtime.status",
        "browser.session.list",
        "browser.session.start",
        "browser.session.status",
        "browser.session.stop",
        "localAgentChat.createMessage",
        "communication.send",
        "communication.sendBatch",
        "communication.reply",
        "ingressEndpoint.configure",
        "ingressEndpoint.refresh",
        "ingressEndpoint.routes",
        "ingressEndpoint.sync",
        "ingressEndpoint.status",
        "communicationContact.list",
        "communicationContact.upsert",
        "communicationContext.query",
        "communicationMembership.list",
        "communicationMembership.upsert",
        "communicationProfile.accountUsage",
        "communicationProfile.get",
        "communicationProfile.list",
        "communicationProfile.upsert",
        "communicationSurface.list",
        "communicationSurface.upsert",
        "communicationTarget.list",
        "communicationTarget.resolve",
        "communicationTarget.upsert",
        "communicationRoute.list",
        "communicationRoute.upsert",
        "toolProfile.resolve",
        "tracker.status",
        "tracker.get",
        "tracker.next",
        "tracker.blockers",
        "tracker.brief",
        "tracker.why",
        "tracker.execute",
        "tracker.verify",
        "tracker.history",
        "tracker.taskActivity",
        "tracker.taskResults",
        "tracker.changed",
        "tracker.search",
        "tracker.createTask",
        "tracker.createTicket",
        "tracker.startDelivery",
        "tracker.updateTask",
        "tracker.updateTaskPriority",
        "tracker.reorderTask",
        "tracker.placeTask",
        "tracker.updateTicket",
        "tracker.patch",
        "tracker.pick",
        "tracker.rejectTask",
        "tracker.reopen",
        "tracker.release",
        "tracker.linkRunPlan",
        "budget.list",
        "budget.queryProject",
        "budget.set",
        "budget.update",
        "context.query",
        "context.timeline",
        "cost.queryAll",
        "hostMcp.status",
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
        "catalog.describe",
        "catalog.list",
        "capability.describe",
        "capability.list",
        "decision.query",
        "experiment.query",
        "learning.query",
        "meta.enums",
        "operation.describe",
        "operation.list",
        "plugin.list",
        "project.create",
        "project.delete",
        "project.get",
        "project.list",
        "project.move",
        "project.update",
        "run.abort",
        "run.children",
        "run.cost",
        "run.finish",
        "run.get",
        "run.ownerGet",
        "run.ownerResolve",
        "run.heartbeat",
        "run.insertStep",
        "run.list",
        "run.listStepCalls",
        "run.listSteps",
        "run.recordStepCall",
        "run.start",
        "runPlan.abort",
        "runPlan.checkConsistency",
        "runPlan.create",
        "runPlan.get",
        "runPlan.getStep",
        "runPlan.list",
        "runPlan.recover",
        "runPlan.reopen",
        "runPlan.start",
        "runPlan.update",
        "runPlan.validate",
        "schema.get",
        "secret.set",
        "provider.describe",
        "provider.list",
        "readiness.check",
        "resource.get",
        "resource.query",
        "schedule.list",
        "schedule.runs",
        "schedule.remove",
        "schedule.set",
        "schedule.toggle",
        "guide.gettingStarted",
        "sitemap.fetch",
        "workflowExtension.get",
        "workflowExtension.list",
        "workflowExtension.delete",
        "workflowExtension.upsert",
        "workflowExtension.validate",
        "workflowTemplate.authoringGuide",
        "workflowTemplate.describe",
        "workflowTemplate.fork",
        "workflowTemplate.list",
        "workflowTemplate.save",
        "workflowTemplate.validate",
        "workspace.bootstrap",
        "workspace.connect",
        "workspace.listBindings",
        "workspace.resolve",
        "workspace.startSession",
        "workspace.updateProfile",
    }
)


_RUN_PLAN_CONTROL: frozenset[str] = frozenset(
    {
        "actionCall.resume",
        "actionCall.retry",
        "run.get",
        "run.ownerGet",
        "run.ownerResolve",
        "run.heartbeat",
        "runPlan.claimStep",
        "runPlan.checkConsistency",
        "runPlan.get",
        "runPlan.getStep",
        "runPlan.list",
        "runPlan.recordStep",
        "runPlan.update",
        "secret.set",
        "tracker.status",
        "tracker.ticketCounts",
        "tracker.agentStats",
        "tracker.get",
        "tracker.next",
        "tracker.blockers",
        "tracker.brief",
        "tracker.why",
        "tracker.execute",
        "tracker.verify",
        "tracker.history",
        "tracker.taskActivity",
        "tracker.taskResults",
        "tracker.changed",
        "tracker.search",
        "tracker.createTask",
        "tracker.createTicket",
        "tracker.startDelivery",
        "tracker.updateTask",
        "tracker.updateTicket",
        "tracker.patch",
        "tracker.pick",
        "tracker.rejectTask",
        "tracker.reopen",
        "tracker.release",
        "tracker.linkRunPlan",
    }
)
_RUN_PLAN_DYNAMIC_TOOLS: frozenset[str] = frozenset(RUN_PLAN_GRANTABLE_TOOL_NAMES)
_RUN_PLAN_STEP_BOUND_CONTROL_TOOLS: frozenset[str] = frozenset(
    {
        "tracker.createTask",
        "tracker.createTicket",
        "tracker.startDelivery",
        "tracker.updateTask",
        "tracker.updateTicket",
        "tracker.patch",
        "tracker.pick",
        "tracker.rejectTask",
        "tracker.reopen",
        "tracker.release",
        "tracker.linkRunPlan",
    }
)
_RUN_PLAN_CONTROLLER_TOOLS: frozenset[str] = _RUN_PLAN_CONTROL | _RUN_PLAN_DYNAMIC_TOOLS
_RUN_PLAN_CONTROLLER_TOOLS |= frozenset({"pattern.list", "pattern.get"})


# The matrix proper. ``__system__`` is explicit bootstrap/setup authority, not
# a workflow execution grant. Operational work remains gated by run-plan step
# grants and provider calls flow through generic action connectors.
SKILL_TOOL_GRANTS: dict[str, frozenset[str]] = {
    SYSTEM_SKILL: _SYSTEM_TOOLS,
    TEST_SKILL: frozenset(),  # full grant; sentinel-checked in check_grant
    RUN_PLAN_CONTROLLER_SKILL: _RUN_PLAN_CONTROLLER_TOOLS,
}


# ---------------------------------------------------------------------------
# Public helpers.
# ---------------------------------------------------------------------------


def is_full_grant(skill_name: str) -> bool:
    """Return ``True`` iff ``skill_name`` carries an unrestricted grant.

    Only the explicit test sentinel bypasses the whitelist. System MCP
    calls use their explicit product-operation grant in ``SKILL_TOOL_GRANTS``.
    """
    return skill_name == TEST_SKILL


def resolve_run_token(
    token: str | None,
    session: Session,
) -> tuple[Run | None, str]:
    """Resolve a request's ``run_token`` to its calling skill.

    Lookup contract:

    - ``token=None`` → ``(None, "__system__")``. Direct MCP calls without
      a run token use the explicit bootstrap/setup allow-list.
    - ``token`` matches a row's ``runs.client_session_id`` →
      ``(run, skill_name)`` where ``skill_name`` comes from
      ``runs.metadata_json.skill_name``.
    - Token does not match any row → ``(None, "__invalid__")``.
    """
    if token is None or token == "":
        return None, SYSTEM_SKILL
    row = session.exec(select(Run).where(Run.client_session_id == token)).first()
    if row is None:
        return None, INVALID_SKILL
    metadata = row.metadata_json or {}
    skill_name = metadata.get("skill_name") or INVALID_SKILL
    return row, skill_name


def check_grant(tool_name: str, skill_name: str) -> None:
    """Raise ``ToolNotGrantedError`` if the skill cannot call the tool.

    The ``__test__`` sentinel remains a full-grant fixture escape hatch,
    but normal system/bootstrap calls use an explicit allow-list.
    """
    if is_full_grant(skill_name):
        return
    allowed = SKILL_TOOL_GRANTS.get(skill_name, frozenset())
    if tool_name in allowed:
        return
    raise ToolNotGrantedError(
        f"skill {skill_name!r} is not granted tool {tool_name!r}",
        data={
            "tool": tool_name,
            "skill": skill_name,
            "allowed": sorted(allowed),
        },
    )


def _model_to_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="python")
    if isinstance(value, dict):
        return dict(value)
    return {}


def _arg_string_set(arguments: dict[str, Any], key: str) -> set[str] | None:
    raw = arguments.get(key)
    if raw is None:
        return None
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return set(raw)
    return None


def _requested_strings(arguments: dict[str, Any], key: str) -> list[str] | None:
    raw = arguments.get(key)
    if raw is None:
        return None
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return list(raw)
    return None


def _deny_context_fields(
    tool_name: str,
    *,
    source: str,
    denied_fields: set[str],
    allowed_fields: set[str],
) -> NoReturn:
    raise ToolNotGrantedError(
        "context fields beyond the direct safe set require a run-plan grant",
        data={
            "tool": tool_name,
            "skill": SYSTEM_SKILL,
            "source": source,
            "denied_fields": sorted(denied_fields),
            "allowed_fields": sorted(allowed_fields),
        },
    )


def _check_direct_context_fields(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    source: str | None = None,
) -> None:
    if source is not None:
        sources = [source]
    else:
        sources = _requested_strings(arguments, "sources") or list(_DEFAULT_CONTEXT_SOURCES)
    requested_fields = _requested_strings(arguments, "fields")
    for item in sources:
        allowed = _SAFE_CONTEXT_FIELDS.get(item)
        if allowed is None:
            continue
        fields = set(requested_fields or allowed)
        denied = fields - allowed
        if denied:
            _deny_context_fields(
                tool_name,
                source=item,
                denied_fields=denied,
                allowed_fields=set(allowed),
            )


def _grant_matches_arguments(
    grant: RunPlanMcpToolGrant,
    arguments: dict[str, Any],
    *,
    session: Session | None = None,
    project_id: int | None = None,
) -> bool:
    if grant.action_refs:
        requested_action_ref = arguments.get("action_ref")
        if not isinstance(requested_action_ref, str):
            plugin_slug = arguments.get("plugin_slug")
            action_key = arguments.get("action_key")
            if isinstance(plugin_slug, str) and isinstance(action_key, str):
                requested_action_ref = f"{plugin_slug}.{action_key}"
        if requested_action_ref not in set(grant.action_refs):
            return False
    if grant.targets:
        if grant.tool_name in RUN_PLAN_OWNER_TOOL_NAMES:
            if arguments.get("canonical_item_id") not in set(grant.targets):
                return False
        else:
            requested_target = arguments.get("to")
            if not isinstance(requested_target, str) or not requested_target.strip():
                return False
            raw = requested_target.strip()
            candidates = {
                raw,
                raw if raw.startswith("communication-target:") else f"communication-target:{raw}",
            }
            if candidates.isdisjoint(set(grant.targets)):
                return False
    if grant.tool_name == "communication.reply" and grant.sources:
        if session is None or project_id is None:
            return False
        if not _communication_reply_source_matches(
            session=session,
            project_id=project_id,
            request_id=arguments.get("request_id"),
            allowed_sources=set(grant.sources),
        ):
            return False
    if grant.plugin_slug is not None and arguments.get("plugin_slug") != grant.plugin_slug:
        return False
    if grant.resource_key is not None and arguments.get("resource_key") != grant.resource_key:
        return False
    if grant.sources and grant.tool_name != "communication.reply":
        requested_sources = _arg_string_set(arguments, "sources")
        if requested_sources is None or not requested_sources <= set(grant.sources):
            return False
    if grant.fields:
        requested_fields = _arg_string_set(arguments, "fields")
        if requested_fields is None or not requested_fields <= set(grant.fields):
            return False
    return True


def _communication_reply_source_matches(
    *,
    session: Session,
    project_id: int,
    request_id: Any,
    allowed_sources: set[str],
) -> bool:
    if not isinstance(request_id, int) or isinstance(request_id, bool):
        return False
    request = session.exec(
        select(AgentRequest).where(
            col(AgentRequest.project_id) == project_id,
            col(AgentRequest.id) == request_id,
        )
    ).first()
    if request is None:
        return False
    candidates: set[str] = set()
    for value in (
        request.source_provider,
        request.source_kind,
        request.source_resource_key,
        request.source_message_ref,
    ):
        if isinstance(value, str) and value:
            candidates.add(value)
    metadata = request.metadata_json or {}
    for key in ("surface_ref", "channel_ref", "chat_ref", "thread_ref", "profile_ref"):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            candidates.add(value)
    if request.source_resource_record_id is not None:
        record = session.get(ResourceRecord, request.source_resource_record_id)
        if record is not None and record.project_id == project_id:
            data = record.data_json or {}
            for key in ("provider_key", "surface_ref", "channel_ref", "chat_ref", "thread_ref"):
                value = data.get(key)
                if isinstance(value, str) and value:
                    candidates.add(value)
    return bool(candidates & allowed_sources)


def _grant_argument_shapes(grants: list[RunPlanMcpToolGrant]) -> list[dict[str, Any]]:
    shapes: list[dict[str, Any]] = []
    for grant in grants:
        shape: dict[str, Any] = {}
        if grant.plugin_slug is not None:
            shape["plugin_slug"] = grant.plugin_slug
        if grant.resource_key is not None:
            shape["resource_key"] = grant.resource_key
        if grant.action_refs:
            shape["action_refs"] = list(grant.action_refs)
        if grant.targets:
            shape["targets"] = list(grant.targets)
        if grant.sources:
            shape["sources"] = list(grant.sources)
        if grant.fields:
            shape["fields"] = list(grant.fields)
        if shape:
            shapes.append(shape)
    return shapes


def _deny_run_plan_tool(
    tool_name: str,
    *,
    reason: str,
    run_id: int | None = None,
    run_plan_id: int | None = None,
    step_id: str | None = None,
    allowed: set[str] | None = None,
    accepted_argument_shapes: list[dict[str, Any]] | None = None,
) -> None:
    data: dict[str, Any] = {
        "tool": tool_name,
        "skill": RUN_PLAN_CONTROLLER_SKILL,
        "run_id": run_id,
        "run_plan_id": run_plan_id,
        "step_id": step_id,
        "allowed": sorted(allowed or set()),
    }
    if accepted_argument_shapes:
        data["accepted_argument_shapes"] = accepted_argument_shapes
    raise ToolNotGrantedError(
        reason,
        data=data,
    )


def _running_run_plan_step(ctx: Any, tool_name: str) -> tuple[RunPlan, RunPlanStep]:
    run = getattr(ctx, "run", None)
    run_id = getattr(ctx, "run_id", None)
    session = getattr(ctx, "session", None)
    if run is None or session is None:
        _deny_run_plan_tool(
            tool_name,
            reason="run-plan scoped tools require a valid run token",
            run_id=run_id,
        )
    assert run is not None
    assert session is not None
    if run.status != RunStatus.RUNNING:
        _deny_run_plan_tool(
            tool_name,
            reason="run-plan scoped tools require a running audit run",
            run_id=run_id,
        )
    metadata_json = getattr(run, "metadata_json", None)
    metadata: dict[str, Any] = metadata_json if isinstance(metadata_json, dict) else {}
    run_plan_id = metadata.get("run_plan_id")
    if metadata.get("stackos_type") != "run-plan" or not isinstance(run_plan_id, int):
        _deny_run_plan_tool(
            tool_name,
            reason="run token is not bound to a StackOS run plan",
            run_id=run_id,
        )
    plan = session.get(RunPlan, run_plan_id)
    if plan is None or plan.run_id != run_id:
        _deny_run_plan_tool(
            tool_name,
            reason="run token is not scoped to this run plan",
            run_id=run_id,
            run_plan_id=run_plan_id,
        )
    if plan.status != RunPlanStatus.STARTED:
        _deny_run_plan_tool(
            tool_name,
            reason="run plan must be started with a running step for this tool",
            run_id=run_id,
            run_plan_id=plan.id,
        )
    steps = list(
        session.exec(
            select(RunPlanStep)
            .where(
                col(RunPlanStep.run_plan_id) == plan.id,
                col(RunPlanStep.status) == RunPlanStepStatus.RUNNING,
            )
            .order_by(col(RunPlanStep.position).asc())
        ).all()
    )
    if len(steps) != 1:
        _deny_run_plan_tool(
            tool_name,
            reason="run-plan scoped tools require exactly one running step",
            run_id=run_id,
            run_plan_id=plan.id,
        )
    return plan, steps[0]


def active_run_plan_step(ctx: Any, tool_name: str) -> tuple[RunPlan, RunPlanStep]:
    """Return the single running step for a valid run-plan controller token."""
    return _running_run_plan_step(ctx, tool_name)


def _check_run_plan_dynamic_grant(tool_name: str, ctx: Any, parsed_arguments: Any) -> None:
    arguments = _model_to_dict(parsed_arguments)
    plan, step = _running_run_plan_step(ctx, tool_name)
    requested_project_id = arguments.get("project_id")
    if requested_project_id != plan.project_id:
        _deny_run_plan_tool(
            tool_name,
            reason="run-plan scoped mutations must target the plan project",
            run_id=getattr(ctx, "run_id", None),
            run_plan_id=plan.id,
            step_id=step.step_id,
        )
    requested_run_id = arguments.get("run_id")
    if requested_run_id is not None and requested_run_id != getattr(ctx, "run_id", None):
        _deny_run_plan_tool(
            tool_name,
            reason="run-plan scoped mutations cannot spoof another run id",
            run_id=getattr(ctx, "run_id", None),
            run_plan_id=plan.id,
            step_id=step.step_id,
        )
    try:
        grants = [
            grant
            for grant in parse_run_plan_mcp_tool_grants(plan.grant_snapshot_json)
            if grant.step_id == step.step_id and grant.tool_name == tool_name
        ]
    except ValueError as exc:
        _deny_run_plan_tool(
            tool_name,
            reason=f"invalid run-plan grant snapshot: {exc}",
            run_id=getattr(ctx, "run_id", None),
            run_plan_id=plan.id,
            step_id=step.step_id,
        )
    allowed = {
        grant.tool_name
        for grant in parse_run_plan_mcp_tool_grants(plan.grant_snapshot_json)
        if grant.step_id == step.step_id
    }
    if not grants:
        _deny_run_plan_tool(
            tool_name,
            reason="tool is not granted to the active run-plan step",
            run_id=getattr(ctx, "run_id", None),
            run_plan_id=plan.id,
            step_id=step.step_id,
            allowed=allowed,
        )
    if tool_name == "action.execute":
        requested_action_ref = arguments.get("action_ref")
        if not isinstance(requested_action_ref, str):
            plugin_slug = arguments.get("plugin_slug")
            action_key = arguments.get("action_key")
            if isinstance(plugin_slug, str) and isinstance(action_key, str):
                requested_action_ref = f"{plugin_slug}.{action_key}"
        if not isinstance(requested_action_ref, str) or requested_action_ref not in set(
            step.action_refs_json or []
        ):
            _deny_run_plan_tool(
                tool_name,
                reason="action.execute must target an action_ref declared on the active step",
                run_id=getattr(ctx, "run_id", None),
                run_plan_id=plan.id,
                step_id=step.step_id,
                allowed=allowed,
            )
    if not any(
        _grant_matches_arguments(
            grant,
            arguments,
            session=ctx.session,
            project_id=plan.project_id,
        )
        for grant in grants
    ):
        _deny_run_plan_tool(
            tool_name,
            reason="tool arguments do not match the active run-plan step grant",
            run_id=getattr(ctx, "run_id", None),
            run_plan_id=plan.id,
            step_id=step.step_id,
            allowed=allowed,
            accepted_argument_shapes=_grant_argument_shapes(grants),
        )


def _reject_plugin_enable_config_json(parsed_arguments: Any) -> None:
    if parsed_arguments is None:
        raise ToolNotGrantedError(
            "verified user plugin enablement requires validated arguments without config_json"
        )
    if isinstance(parsed_arguments, dict):
        if "config_json" in parsed_arguments:
            raise ToolNotGrantedError(
                "verified user plugin enablement cannot change plugin configuration"
            )
        return
    model_fields_set = getattr(parsed_arguments, "model_fields_set", None)
    if isinstance(model_fields_set, set | frozenset):
        if (
            "config_json" in model_fields_set
            or getattr(parsed_arguments, "config_json", None) is not None
        ):
            raise ToolNotGrantedError(
                "verified user plugin enablement cannot change plugin configuration"
            )
        return
    raise ToolNotGrantedError(
        "verified user plugin enablement requires validated arguments without config_json"
    )


def check_call_grant(tool_name: str, ctx: Any, parsed_arguments: Any | None = None) -> None:
    """Context-aware grant check used by the MCP dispatcher.

    Run-plan controller tokens also pass through a dynamic step check for
    generic mutation tools so a stored run plan, not agent discretion, defines
    what can be called.
    """
    from stackos.repositories.project_access import PLUGIN_ACTIVATION_OPERATIONS, user_principal

    if tool_name in PLUGIN_ACTIVATION_OPERATIONS and ctx.principal is not None:
        settings = ctx.extras.get("settings")
        principal = user_principal(ctx.session)
        if (
            principal is None
            or ctx.principal != principal
            or settings is None
            or settings.process_role != "server"
            or settings.environment_id != principal.environment_id
            or ctx.extras.get("surface") != "rest"
            or ctx.extras.get("auth_scope") != "verified-user"
            or ctx.run_token is not None
            or getattr(ctx, "run", None) is not None
            or ctx.session.info.get("local_runtime_connection_id") is not None
        ):
            raise ToolNotGrantedError("plugin activation requires direct verified owner authority")
        if tool_name == "plugin.enable":
            _reject_plugin_enable_config_json(parsed_arguments)
        return
    if tool_name == "tracker.updateTaskContent":
        settings = ctx.extras.get("settings")
        principal = user_principal(ctx.session)
        if (
            principal is None
            or ctx.principal != principal
            or settings is None
            or settings.process_role != "server"
            or settings.environment_id != principal.environment_id
            or ctx.extras.get("surface") != "rest"
            or ctx.extras.get("auth_scope") != "verified-user"
            or ctx.run_token is not None
            or ctx.session.info.get("local_runtime_connection_id") is not None
        ):
            raise ToolNotGrantedError("task content requires direct verified owner authority")
        return
    from stackos.auth_providers.repository.access import ACCOUNT_SETUP_OPERATIONS

    if tool_name in ACCOUNT_SETUP_OPERATIONS and ctx.principal is not None:
        if (
            ctx.extras.get("surface") != "rest"
            or ctx.extras.get("auth_scope") != "verified-user"
            or ctx.run_token is not None
        ):
            raise ToolNotGrantedError("Account setup requires direct verified owner authority")
        return
    from stackos.operations.local_runtime import (
        CONNECTION_OPERATIONS,
        EXCHANGE_OPERATIONS,
        RUNTIME_OPERATIONS,
    )

    if tool_name in CONNECTION_OPERATIONS:
        arguments = _model_to_dict(parsed_arguments)
        settings = ctx.extras.get("settings")
        scope = ctx.extras.get("auth_scope")
        if (
            ctx.principal is None
            or settings is None
            or settings.process_role != "server"
            or ctx.extras.get("surface") != "rest"
            or scope not in {"verified-user", "local-runtime"}
            or (scope == "local-runtime" and tool_name not in RUNTIME_OPERATIONS)
            or (tool_name in EXCHANGE_OPERATIONS and scope != "local-runtime")
            or ctx.run_token is not None
            or arguments.get("idempotency_key") is not None
            or arguments.get("expected_etag") is not None
        ):
            raise ToolNotGrantedError("computer setup requires direct verified owner authority")
        return
    skill_name = getattr(ctx, "skill_name", INVALID_SKILL)
    check_grant(tool_name, skill_name)
    if tool_name in RUN_PLAN_OWNER_TOOL_NAMES and skill_name != RUN_PLAN_CONTROLLER_SKILL:
        raise ToolNotGrantedError(
            "ownership mutations require a current run-plan controller grant",
            data={"tool_name": tool_name, "skill_name": skill_name},
        )
    if skill_name == SYSTEM_SKILL:
        arguments = _model_to_dict(parsed_arguments)
        if tool_name == "context.query":
            _check_direct_context_fields(tool_name, arguments)
        elif tool_name == "context.timeline":
            _check_direct_context_fields(tool_name, arguments, source="events")
        elif tool_name == "learning.query":
            _check_direct_context_fields(tool_name, arguments, source="learnings")
        elif tool_name == "experiment.query":
            _check_direct_context_fields(tool_name, arguments, source="experiments")
        elif tool_name == "decision.query":
            _check_direct_context_fields(tool_name, arguments, source="decisions")
        return
    if skill_name != RUN_PLAN_CONTROLLER_SKILL:
        return
    if tool_name in _RUN_PLAN_STEP_BOUND_CONTROL_TOOLS:
        _running_run_plan_step(ctx, tool_name)
        return
    if tool_name not in _RUN_PLAN_DYNAMIC_TOOLS:
        return
    _check_run_plan_dynamic_grant(tool_name, ctx, parsed_arguments)
    if tool_name in RUN_PLAN_OWNER_TOOL_NAMES:
        # Keep item binding ahead of dispatcher idempotency replay on every adapter.
        from stackos.repositories.tracker import TrackerRepository

        arguments = _model_to_dict(parsed_arguments)
        plan, step = _running_run_plan_step(ctx, tool_name)
        assert plan.id is not None and step.id is not None
        TrackerRepository(ctx.session).require_owner_execution_binding(
            project_id=plan.project_id,
            canonical_item_id=arguments["canonical_item_id"],
            run_plan_id=plan.id,
            run_plan_step_id=step.id,
        )


__all__ = [
    "INVALID_SKILL",
    "RUN_PLAN_CONTROLLER_SKILL",
    "SKILL_TOOL_GRANTS",
    "SYSTEM_SKILL",
    "TEST_SKILL",
    "active_run_plan_step",
    "check_call_grant",
    "check_grant",
    "is_full_grant",
    "resolve_run_token",
]
