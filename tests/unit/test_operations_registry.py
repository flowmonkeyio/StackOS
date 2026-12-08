from __future__ import annotations

import pytest

from stackos.operations.registry import build_operation_registry
from stackos.repositories.base import NotFoundError
from stackos.workflows import validate_workflow_template_obj


def test_review_replacement_is_one_scoped_registered_contract():
    from pydantic import ValidationError

    spec = build_operation_registry().get("tracker.startDelivery")
    request = {
        "project_id": 1,
        "task_key": "prepared",
        "project_dir": "/candidate",
        "replace_review": {
            "ticket_key": "implementation",
            "expected_attempt": 1,
            "expected_review_thread_id": "exact-thread",
            "expected_candidate_commit_sha": "a" * 40,
            "expected_reviewer_snapshot_digest": "b" * 64,
            "reason": "Operator authorized recovery",
        },
    }
    assert spec.grant_policy == "direct-tracker-write"
    assert spec.surfaces.mcp.enabled and spec.surfaces.rest.enabled and spec.surfaces.cli.enabled
    assert not spec.surfaces.rest.browser_safe
    assert spec.input_model.model_validate(request).replace_review.expected_attempt == 1
    for extra in ("agents", "review_agent", "host_key", "agent_assignments"):
        with pytest.raises(ValidationError):
            spec.input_model.model_validate(
                {**request, extra: "codex" if extra == "host_key" else {}}
            )
    for extra in ("instructions", "native_settings", "approval_policy", "project_dir"):
        with pytest.raises(ValidationError):
            spec.input_model.model_validate(
                {**request, "replace_review": {**request["replace_review"], extra: "override"}}
            )
    for missing in request["replace_review"]:
        incomplete = dict(request["replace_review"])
        incomplete.pop(missing)
        with pytest.raises(ValidationError):
            spec.input_model.model_validate({**request, "replace_review": incomplete})


def test_operation_registry_documents_core_operations() -> None:
    registry = build_operation_registry()

    names = {item.name for item in registry.all()}
    assert len(names) == 283
    assert {
        "maintenance.prepareUpgrade",
        "maintenance.upgradeStatus",
        "maintenance.finishUpgrade",
    } <= names
    assert not names.intersection(
        {"actionCall.aggregate", "actionCall.aggregateAll", "actionCall.queryAll"}
    )
    assert {
        "action.execute",
        "projectSetup.get",
        "projectSetup.start",
        "projectSetup.report",
        "projectSetup.answer",
        "projectSetup.continue",
        "projectSetup.cancel",
        "projectSetup.setReminders",
        "actionCall.cancel",
        "actionCall.get",
        "actionCall.items",
        "actionCall.pause",
        "actionCall.query",
        "actionCall.resume",
        "actionCall.retry",
        "tracker.ticketCounts",
        "tracker.ticketCountsAll",
        "tracker.agentStats",
        "tracker.agentStatsAll",
        "tracker.activeTasks",
        "tracker.activeTasksAll",
        "tracker.deliveryCapacity",
        "tracker.setDeliveryCapacity",
        "tracker.updateTaskContent",
        "tracker.startDelivery",
        "tracker.configureDelivery",
        "hostMcp.status",
        "hostMcp.subscriptions",
        "hostMcp.listAccounts",
        "hostMcp.adoptAccount",
        "hostMcp.addAccount",
        "hostMcp.completeAccountEnrollment",
        "hostMcp.cancelAccountEnrollment",
        "hostMcp.selectAccount",
        "hostMcp.refreshAccount",
        "project.portfolio",
        "project.delete",
        "project.reconcileFileOwnership",
        "secret.set",
        "schema.get",
        "account.list",
        "account.application.status",
        "account.session.status",
        "account.session.connect",
        "account.session.disconnect",
        "account.create",
        "account.get",
        "account.update",
        "connection.list",
        "communicationProfile.accountUsage",
        "ingressEndpoint.confirmManualUpdate",
        "workflowTemplate.authoringGuide",
        "workflowTemplate.describe",
        "resource.query",
        "resource.upsert",
        "artifact.create",
        "artifact.update",
        "artifact.archive",
        "artifact.supersede",
        "artifact.read",
        "artifact.download",
        "artifact.upload",
        "actionCall.download",
        "context.query",
        "learning.query",
        "decision.record",
        "budget.set",
        "run.start",
        "workspace.updateProfile",
        "integration.list",
        "readiness.check",
        "workflowExtension.upsert",
        "workflowExtension.delete",
        "tracker.rejectTask",
        "tracker.reopen",
        "runPlan.recover",
        "runPlan.reopen",
        "executionContext.create",
        "executionContext.get",
        "executionContext.list",
        "executionContext.discover",
        "executionContext.resolve",
        "executionContext.update",
        "executionContext.link",
        "executionContext.unlink",
        "executionContext.artifact.list",
        "executionContext.artifact.read",
        "skillPreset.list",
        "skillPreset.describe",
        "skillPreset.resolveForWorkflow",
        "browser.runtime.status",
        "browser.session.start",
        "guide.gettingStarted",
        "backup.status",
        "backup.configure",
        "backup.create",
        "projectAgent.list",
        "projectAgent.get",
        "projectAgent.create",
        "projectAgent.update",
    } <= names

    getting_started = registry.get("guide.gettingStarted").describe_out()
    assert getting_started.category == "setup"

    artifact_upload = registry.get("artifact.upload").describe_out()
    assert artifact_upload.category == "resources"
    assert artifact_upload.mutating is True
    assert artifact_upload.read_only is False
    assert artifact_upload.grant_policy == "run-plan-step-grant"
    assert artifact_upload.secret_policy == "no-secret-output"
    assert artifact_upload.idempotency_policy == "handler"
    assert artifact_upload.surfaces["mcp"].enabled is True
    assert artifact_upload.surfaces["rest"].enabled is True
    assert artifact_upload.surfaces["rest"].browser_safe is False
    assert artifact_upload.surfaces["cli"].enabled is True
    assert artifact_upload.response_policy.default_mode == "raw"
    assert artifact_upload.response_policy.allowed_modes == ["raw"]
    assert artifact_upload.response_policy.ack_safe is False
    assert "WriteEnvelope" in artifact_upload.output_schema["title"]
    assert getting_started.read_only is True
    assert getting_started.grant_policy == "direct-read"
    assert getting_started.response_policy.default_mode == "raw"
    assert getting_started.response_policy.allowed_modes == ["compact", "raw"]
    assert getting_started.examples[0].arguments == {}
    assert any("link guide_url" in item for item in [getting_started.purpose])

    described = registry.get("action.execute").describe_out()

    assert described.name == "action.execute"
    assert described.mutating is True
    assert described.surfaces["mcp"].enabled is True
    assert described.surfaces["rest"].enabled is True
    assert described.surfaces["cli"].enabled is True
    assert described.grant_policy == "run-plan-step-action-ref"
    assert described.response_policy.default_mode == "compact"
    assert described.response_policy.allowed_modes == ["compact", "raw"]
    assert described.response_policy.raw_only_reason is None
    assert "properties" in described.input_schema
    assert "project_id" in described.input_schema["properties"]
    assert described.input_schema["properties"]["response_mode"]["enum"] == [
        "compact",
        "raw",
        "standard",
        "verbose",
    ]
    assert "WriteEnvelope" in described.output_schema["title"]
    assert any("run_token" in item for item in described.prerequisites)
    assert described.examples[0].arguments["action_ref"] == "utils.sitemap.fetch"

    secret_set = registry.get("secret.set").describe_out()
    assert secret_set.surfaces["mcp"].enabled is True
    assert secret_set.surfaces["rest"].enabled is False
    assert secret_set.surfaces["cli"].enabled is False
    assert secret_set.input_schema["properties"]["value"]["writeOnly"] is True
    assert secret_set.secret_policy == "write-only-input-no-secret-output"

    direct_action = registry.get("action.run").describe_out()
    assert direct_action.surfaces["mcp"].enabled is True
    assert direct_action.surfaces["rest"].enabled is True
    assert direct_action.surfaces["cli"].command == "actions run"
    assert direct_action.grant_policy == "direct-action-policy"
    assert direct_action.response_policy.default_mode == "compact"
    assert direct_action.response_policy.allowed_modes == ["compact", "raw"]
    assert any("confirm_direct=true" in item for item in direct_action.prerequisites)
    assert any("intent_id or idempotency_key" in item for item in direct_action.prerequisites)

    action_list = registry.get("action.list").describe_out()
    assert action_list.category == "actions"
    assert action_list.surfaces["mcp"].enabled is True
    assert action_list.surfaces["rest"].enabled is True
    assert action_list.surfaces["cli"].command == "actions list"
    assert action_list.grant_policy == "direct-read"
    assert any("currently usable action refs" in item for item in [action_list.purpose])

    action_call_get = registry.get("actionCall.get").describe_out()
    assert action_call_get.surfaces["mcp"].enabled is True
    assert action_call_get.surfaces["rest"].enabled is True
    assert action_call_get.surfaces["cli"].enabled is True
    assert action_call_get.surfaces["cli"].command == "ops call actionCall.get"
    assert action_call_get.grant_policy == "direct-read"
    assert action_call_get.read_only is True

    for name, policy in {
        "actionCall.query": "direct-read",
        "tracker.ticketCounts": "direct-read",
        "tracker.ticketCountsAll": "local-admin-read",
        "tracker.agentStats": "direct-read",
        "tracker.taskActivity": "direct-read",
        "tracker.taskResults": "direct-read",
        "tracker.agentStatsAll": "local-admin-read",
        "project.portfolio": "local-admin-read",
    }.items():
        overview = registry.get(name).describe_out()
        assert overview.read_only is True
        assert overview.grant_policy == policy
        assert overview.secret_policy == "no-secret-output"
        assert overview.response_policy.allowed_modes == ["compact", "raw"]
        assert overview.response_policy.ack_safe is False
        assert all(surface.enabled for surface in overview.surfaces.values())
        assert overview.surfaces["cli"].command == f"ops call {name}"

    integration_list = registry.get("integration.list").describe_out()
    assert integration_list.category == "setup"
    assert integration_list.surfaces["mcp"].enabled is True
    assert integration_list.surfaces["rest"].enabled is True
    assert integration_list.surfaces["cli"].command == "ops call integration.list"
    assert integration_list.grant_policy == "direct-read"
    assert any(
        "compact project integration inventory" in item for item in [integration_list.purpose]
    )

    agent_request = registry.get("agentRequest.claim").describe_out()
    assert agent_request.surfaces["mcp"].enabled is True
    assert agent_request.surfaces["rest"].enabled is True
    assert agent_request.surfaces["cli"].command == "agent-requests claim"
    assert agent_request.grant_policy == "direct-work-queue-write"
    assert any("idempotency_key" in item for item in agent_request.prerequisites)

    create_request = registry.get("agentRequest.create").describe_out()
    assert create_request.grant_policy == "run-plan-step-grant"
    assert any("run_token" in item for item in create_request.prerequisites)

    prepare_request = registry.get("agentRequest.prepareRunPlan").describe_out()
    assert prepare_request.surfaces["cli"].command == "agent-requests prepare-run-plan"
    assert prepare_request.grant_policy == "direct-work-queue-write"
    assert any("does not infer intent" in item for item in prepare_request.prerequisites)

    agent_preset_resolution = registry.get("agentPreset.resolveForWorkflow").describe_out()
    assert agent_preset_resolution.surfaces["mcp"].enabled is True
    assert agent_preset_resolution.surfaces["rest"].enabled is True
    assert agent_preset_resolution.surfaces["cli"].command == (
        "ops call agentPreset.resolveForWorkflow"
    )
    assert agent_preset_resolution.grant_policy == "direct-read"
    assert any("StackOS skill" in item for item in agent_preset_resolution.prerequisites)

    skill_preset_resolution = registry.get("skillPreset.resolveForWorkflow").describe_out()
    assert skill_preset_resolution.category == "agents"
    assert skill_preset_resolution.surfaces["mcp"].enabled is True
    assert skill_preset_resolution.surfaces["rest"].enabled is True
    assert skill_preset_resolution.surfaces["cli"].command == (
        "ops call skillPreset.resolveForWorkflow"
    )
    assert skill_preset_resolution.grant_policy == "direct-read"
    assert any("workflow template key" in item for item in skill_preset_resolution.prerequisites)

    communication_profile = registry.get("communicationProfile.upsert").describe_out()
    assert communication_profile.surfaces["mcp"].enabled is True
    assert communication_profile.surfaces["rest"].enabled is True
    assert communication_profile.surfaces["rest"].browser_safe is True
    assert communication_profile.surfaces["cli"].command == "ops call communicationProfile.upsert"
    assert communication_profile.grant_policy == "direct-setup-write"
    assert any("provider_facets" in item for item in communication_profile.prerequisites)

    target_resolver = registry.get("communicationTarget.resolve").describe_out()
    assert target_resolver.surfaces["mcp"].enabled is True
    assert target_resolver.surfaces["rest"].enabled is True
    assert target_resolver.surfaces["cli"].command == "ops call communicationTarget.resolve"
    assert target_resolver.grant_policy == "direct-read"
    assert any("before sending" in item for item in [target_resolver.purpose])

    context_query = registry.get("communicationContext.query").describe_out()
    assert context_query.surfaces["mcp"].enabled is True
    assert context_query.grant_policy == "direct-read"
    assert any("never fetches live provider history" in item for item in [context_query.purpose])

    communication_send = registry.get("communication.send").describe_out()
    assert communication_send.surfaces["mcp"].enabled is True
    assert communication_send.surfaces["rest"].enabled is True
    assert communication_send.surfaces["cli"].command == "ops call communication.send"
    assert communication_send.grant_policy == "direct-communication-send"
    assert any("StackOS resolves profile" in item for item in [communication_send.purpose])

    communication_reply = registry.get("communication.reply").describe_out()
    assert communication_reply.surfaces["mcp"].enabled is True
    assert communication_reply.surfaces["rest"].enabled is True
    assert communication_reply.grant_policy == "direct-communication-send"
    assert any("origin surface/thread" in item for item in [communication_reply.purpose])

    local_chat = registry.get("localAgentChat.createMessage").describe_out()
    assert local_chat.surfaces["mcp"].enabled is True
    assert local_chat.surfaces["rest"].enabled is True
    assert local_chat.surfaces["cli"].command == "ops call localAgentChat.createMessage"
    assert local_chat.grant_policy == "direct-work-queue-write"
    assert any("never invokes a model" in item for item in [local_chat.purpose])

    operation_list = registry.get("operation.list").describe_out()
    assert operation_list.surfaces["mcp"].enabled is True
    assert operation_list.surfaces["rest"].enabled is True
    assert operation_list.surfaces["cli"].command == "ops list"
    assert operation_list.grant_policy == "direct-read"
    assert operation_list.input_schema["properties"]["response_mode"]["enum"] == [
        "compact",
        "raw",
        "standard",
        "verbose",
    ]
    assert operation_list.input_schema["properties"]["mode"]["default"] == "grouped"
    assert any(
        "available StackOS operation inventory" in item for item in operation_list.when_to_use
    )

    workspace_session = registry.get("workspace.startSession").describe_out()
    runtime_schema = workspace_session.input_schema["properties"]["runtime"]
    startup_schema = workspace_session.input_schema["properties"]
    assert startup_schema["global_session"]["default"] is False
    assert "project_id" in startup_schema
    assert "runtime" not in workspace_session.input_schema.get("required", [])
    assert "inject" in runtime_schema["description"]

    operation_describe = registry.get("operation.describe").describe_out()
    assert operation_describe.surfaces["mcp"].enabled is True
    assert operation_describe.surfaces["rest"].enabled is True
    assert operation_describe.surfaces["cli"].command == "ops describe"
    assert operation_describe.grant_policy == "direct-read"
    assert operation_describe.examples[1].arguments["name"] == "operation.describe"

    schema_get = registry.get("schema.get").describe_out()
    assert schema_get.category == "operations"
    assert schema_get.surfaces["mcp"].enabled is True
    assert schema_get.surfaces["rest"].enabled is True
    assert schema_get.surfaces["cli"].command == "ops call schema.get"
    assert schema_get.grant_policy == "direct-read"
    assert schema_get.response_policy.default_mode == "raw"
    assert schema_get.response_policy.allowed_modes == ["raw"]
    assert schema_get.examples[0].arguments["schema_ref"] == "stackos.action-output.v1"

    account_list = registry.get("account.list").describe_out()
    assert account_list.surfaces["mcp"].enabled is True
    assert account_list.surfaces["rest"].path == "/api/v1/auth/accounts"
    assert account_list.surfaces["cli"].command == "ops call account.list"
    assert account_list.grant_policy == "direct-read"
    assert any("credential_ref" in item for item in account_list.returns)

    account_create = registry.get("account.create").describe_out()
    assert account_create.surfaces["rest"].path == "/api/v1/auth/accounts/{provider_key}"
    assert account_create.surfaces["mcp"].enabled is False
    assert account_create.surfaces["cli"].enabled is False
    assert account_create.input_schema["properties"]["fields"]["writeOnly"] is True
    assert account_create.secret_policy == "write-only-input-no-secret-output"

    account_get = registry.get("account.get").describe_out()
    assert account_get.surfaces["rest"].path == "/api/v1/auth/accounts/{credential_ref}"
    assert account_get.read_only is True
    assert account_get.secret_policy == "no-secret-output"

    application_status = registry.get("account.application.status").describe_out()
    assert application_status.surfaces["rest"].enabled is True
    assert application_status.surfaces["rest"].browser_safe is True
    assert application_status.surfaces["mcp"].enabled is False
    assert application_status.surfaces["cli"].enabled is False
    assert application_status.secret_policy == "no-secret-output"
    with pytest.raises(NotFoundError):
        registry.get("account.application.status", surface="mcp")

    account_update = registry.get("account.update").describe_out()
    assert account_update.surfaces["rest"].path == "/api/v1/auth/accounts/{credential_ref}"
    assert account_update.surfaces["mcp"].enabled is False
    assert account_update.input_schema["properties"]["fields"]["writeOnly"] is True

    connection_list = registry.get("connection.list").describe_out()
    assert connection_list.surfaces["rest"].path == (
        "/api/v1/projects/{project_id}/connections/accounts"
    )
    for operation_name in ("connection.attach", "connection.detach"):
        connection_write = registry.get(operation_name).describe_out()
        assert connection_write.surfaces["rest"].enabled is True
        assert connection_write.grant_policy == "local-admin-auth-write"

    account_test = registry.get("account.test").describe_out()
    assert account_test.surfaces["mcp"].enabled is True
    assert account_test.surfaces["rest"].enabled is True
    assert account_test.surfaces["cli"].command == "ops call account.test"
    assert account_test.grant_policy == "direct-setup-write"
    assert any("account.list" in item for item in account_test.prerequisites)

    account_start = registry.get("account.start").describe_out()
    assert account_start.surfaces["rest"].path == ("/api/v1/auth/accounts/{provider_key}/start")

    for name, verb in (
        ("account.session.status", "status"),
        ("account.session.connect", "connect"),
        ("account.session.disconnect", "disconnect"),
    ):
        control = registry.get(name).describe_out()
        assert control.surfaces["mcp"].enabled is True
        assert control.surfaces["cli"].command == f"ops call {name}"
        suffix = "" if verb == "status" else f"/{verb}"
        assert control.surfaces["rest"].path == (
            "/api/v1/projects/{project_id}/connections/accounts/{credential_ref}/session" + suffix
        )
        assert control.grant_policy == ("direct-read" if verb == "status" else "direct-setup-write")
        assert control.response_policy.allowed_modes == ["compact", "raw"]
        assert "project_id" in control.input_schema["properties"]

    auth_callback = registry.get("auth.callback").describe_out()
    assert auth_callback.surfaces["rest"].enabled is True
    assert auth_callback.surfaces["rest"].path == "/api/v1/auth/oauth/callback"
    assert auth_callback.surfaces["mcp"].enabled is False
    assert auth_callback.surfaces["cli"].enabled is False
    assert auth_callback.grant_policy == "public-oauth-callback"
    assert auth_callback.secret_policy == "no-secret-output"

    browser_status = registry.get("browser.session.status").describe_out()
    assert browser_status.category == "browser"
    assert browser_status.mutating is False
    assert "native CLI context" in browser_status.summary
    assert "cli_argv" in browser_status.output_schema["properties"]
    assert "browser.cli.run" not in {operation.name for operation in registry.all()}

    project_list = registry.get("project.list").describe_out()
    assert project_list.surfaces["mcp"].enabled is True
    assert project_list.grant_policy == "direct-setup-read"
    assert any("workspace.resolve" in item for item in project_list.when_to_use)

    workspace_bootstrap = registry.get("workspace.bootstrap").describe_out()
    assert workspace_bootstrap.surfaces["mcp"].enabled is True
    assert workspace_bootstrap.mutating is True
    assert workspace_bootstrap.grant_policy == "direct-setup-write"
    assert any("idempotent" in item for item in [workspace_bootstrap.purpose])

    workspace_session = registry.get("workspace.startSession").describe_out()
    assert workspace_session.surfaces["mcp"].enabled is True
    assert workspace_session.mutating is True
    assert workspace_session.grant_policy == "direct-setup-write"
    assert any("auto_bootstrap=false" in item for item in workspace_session.prerequisites)

    ingress = registry.get("ingressEndpoint.configure").describe_out()
    assert ingress.surfaces["mcp"].enabled is True
    assert ingress.surfaces["rest"].enabled is True
    assert ingress.surfaces["rest"].browser_safe is True
    assert ingress.surfaces["cli"].command == "ops call ingressEndpoint.configure"
    assert ingress.mutating is True
    assert ingress.grant_policy == "direct-setup-write"
    assert any("driver_config" in item for item in ingress.prerequisites)

    ingress_refresh = registry.get("ingressEndpoint.refresh").describe_out()
    assert ingress_refresh.mutating is True
    assert ingress_refresh.read_only is False
    assert ingress_refresh.surfaces["rest"].browser_safe is True
    assert ingress_refresh.response_policy.allowed_modes == ["compact", "raw"]

    ingress_sync = registry.get("ingressEndpoint.sync").describe_out()
    assert ingress_sync.mutating is True
    assert ingress_sync.read_only is False
    assert ingress_sync.surfaces["rest"].browser_safe is True
    assert ingress_sync.response_policy.allowed_modes == ["compact", "raw"]

    ingress_confirmation = registry.get("ingressEndpoint.confirmManualUpdate").describe_out()
    assert ingress_confirmation.mutating is True
    assert ingress_confirmation.surfaces["mcp"].enabled is False
    assert ingress_confirmation.surfaces["rest"].enabled is True
    assert ingress_confirmation.surfaces["rest"].browser_safe is True
    assert ingress_confirmation.surfaces["cli"].enabled is True
    assert ingress_confirmation.grant_policy == "local-admin-auth-write"

    resolver = registry.get("toolProfile.resolve").describe_out()
    assert resolver.surfaces["mcp"].enabled is True
    assert resolver.surfaces["rest"].enabled is True
    assert resolver.surfaces["cli"].command == "ops call toolProfile.resolve"
    assert resolver.grant_policy == "direct-read"
    assert any("credential_ref" in item for item in resolver.returns)

    readiness = registry.get("readiness.check").describe_out()
    assert readiness.category == "setup"
    assert readiness.surfaces["mcp"].enabled is True
    assert readiness.surfaces["rest"].enabled is True
    assert readiness.surfaces["cli"].command == "ops call readiness.check"
    assert readiness.grant_policy == "direct-read"
    assert any("global Account inventory gaps" in item for item in readiness.prerequisites)

    workflow_extension = registry.get("workflowExtension.upsert").describe_out()
    assert workflow_extension.category == "workflow"
    assert workflow_extension.surfaces["mcp"].enabled is True
    assert workflow_extension.surfaces["rest"].enabled is True
    assert workflow_extension.surfaces["cli"].command == "ops call workflowExtension.upsert"
    assert workflow_extension.grant_policy == "direct-setup-write"
    assert any("base workflow should stay generic" in item for item in [workflow_extension.purpose])
    extension_source = workflow_extension.input_schema["properties"]["source"]
    assert "template-origin filter" in extension_source["description"]
    assert "not workflow provenance" in extension_source["description"]
    assert extension_source["anyOf"][0]["pattern"] == "^(plugin|project|user|repo)$"
    assert (
        "not source" in workflow_extension.input_schema["properties"]["created_by"]["description"]
    )

    authoring_guide = registry.get("workflowTemplate.authoringGuide").describe_out()
    assert authoring_guide.category == "workflow"
    assert authoring_guide.surfaces["mcp"].enabled is True
    assert authoring_guide.surfaces["rest"].enabled is True
    assert authoring_guide.surfaces["cli"].command == "ops call workflowTemplate.authoringGuide"
    assert authoring_guide.grant_policy == "direct-read"
    assert any("single source of truth" in item for item in [authoring_guide.purpose])

    workflow_save = registry.get("workflowTemplate.save").describe_out()
    assert workflow_save.grant_policy == "direct-setup-write"
    assert registry.get("workflowTemplate.fork").describe_out().grant_policy == "direct-setup-write"
    save_example = workflow_save.examples[0].arguments["template_json"]
    assert validate_workflow_template_obj(save_example).valid is True

    run_plan = registry.get("runPlan.claimStep").describe_out()
    assert run_plan.surfaces["mcp"].enabled is True
    assert run_plan.surfaces["rest"].enabled is True
    assert run_plan.surfaces["cli"].command == "run-plans claim-step"
    assert run_plan.grant_policy == "run-plan-controller"
    assert any("run_token" in item for item in run_plan.prerequisites)

    run_plan_recover = registry.get("runPlan.recover").describe_out()
    assert run_plan_recover.surfaces["mcp"].enabled is True
    assert run_plan_recover.surfaces["rest"].enabled is True
    assert run_plan_recover.surfaces["cli"].command == "run-plans recover"
    assert run_plan_recover.mutating is True
    assert run_plan_recover.read_only is False
    assert run_plan_recover.response_policy.allowed_modes == ["compact", "raw"]
    assert run_plan_recover.grant_policy == "direct-run-audit-write"
    assert any("system-recoverable" in item for item in run_plan_recover.prerequisites)

    run_plan_reopen = registry.get("runPlan.reopen").describe_out()
    assert run_plan_reopen.surfaces["mcp"].enabled is True
    assert run_plan_reopen.surfaces["rest"].enabled is True
    assert run_plan_reopen.surfaces["cli"].command == "run-plans reopen"
    assert run_plan_reopen.mutating is True
    assert run_plan_reopen.read_only is False
    assert run_plan_reopen.response_policy.allowed_modes == ["compact", "raw"]
    assert run_plan_reopen.grant_policy == "direct-run-audit-write"
    assert any("human-readable reason" in item for item in run_plan_reopen.prerequisites)
    assert "tracker.reopen" in run_plan_reopen.purpose

    tracker_next = registry.get("tracker.next").describe_out()
    assert tracker_next.surfaces["mcp"].enabled is True
    assert tracker_next.surfaces["rest"].enabled is True
    assert tracker_next.surfaces["cli"].command == "tracker next"
    assert tracker_next.grant_policy == "direct-read"
    assert tracker_next.input_schema["properties"]["response_mode"]["enum"] == [
        "compact",
        "raw",
        "standard",
        "verbose",
    ]
    assert any("bounded project work context" in item for item in tracker_next.when_to_use)

    tracker_patch = registry.get("tracker.patch").describe_out()
    assert tracker_patch.surfaces["mcp"].enabled is True
    assert tracker_patch.surfaces["rest"].enabled is True
    assert tracker_patch.surfaces["cli"].command == "tracker patch"
    assert tracker_patch.grant_policy == "direct-tracker-write"
    assert "WriteEnvelope" in tracker_patch.output_schema["title"]

    tracker_reject = registry.get("tracker.rejectTask").describe_out()
    assert tracker_reject.surfaces["mcp"].enabled is True
    assert tracker_reject.surfaces["rest"].enabled is True
    assert tracker_reject.surfaces["cli"].command == "tracker reject-task"
    assert tracker_reject.grant_policy == "direct-tracker-write"
    assert "one clear terminal state" in tracker_reject.purpose

    tracker_reopen = registry.get("tracker.reopen").describe_out()
    assert tracker_reopen.surfaces["mcp"].enabled is True
    assert tracker_reopen.surfaces["rest"].enabled is True
    assert tracker_reopen.surfaces["cli"].command == "tracker reopen"
    assert tracker_reopen.grant_policy == "direct-tracker-write"
    assert "plain tracker task or a mirrored workflow run plan" in tracker_reopen.purpose


def test_operation_registry_surface_filter() -> None:
    registry = build_operation_registry()

    cli_names = {item.name for item in registry.by_surface("cli")}
    assert cli_names == {item.name for item in registry.all()} - {
        "hostMcp.subscriptions",
        "hostMcp.listAccounts",
        "hostMcp.adoptAccount",
        "hostMcp.addAccount",
        "hostMcp.completeAccountEnrollment",
        "hostMcp.cancelAccountEnrollment",
        "hostMcp.selectAccount",
        "hostMcp.refreshAccount",
        "projectSetup.start",
        "projectSetup.report",
        "projectSetup.answer",
        "projectSetup.continue",
        "projectSetup.cancel",
        "localRuntime.authorize",
        "localRuntime.list",
        "localRuntime.status",
        "localRuntime.revoke",
        "localRuntime.reconcile",
        "localRuntime.poll",
        "localRuntime.report",
        "projectAgent.list",
        "projectAgent.get",
        "projectAgent.create",
        "projectAgent.update",
        "desktop.availability",
        "account.application.status",
        "account.create",
        "account.get",
        "account.update",
        "account.authorization.status",
        "account.authorization.submit",
        "account.authorization.cancel",
        "auth.callback",
        "secret.set",
        "tracker.configureDelivery",
    }
    assert {
        "workflowTemplate.describe",
        "resource.query",
        "context.query",
        "budget.set",
        "run.start",
        "workspace.updateProfile",
    } <= cli_names
    assert registry.get("runPlan.update").surfaces.cli.enabled is True
    assert registry.get("runPlan.update").surfaces.cli.command == "run-plans approve"
    assert registry.get("runPlan.update").surfaces.mcp.enabled is True
    assert registry.get("runPlan.update").grant_policy == "direct-run-audit-write"
    assert registry.list_out(surface="rest").items[0].surfaces["rest"].enabled is True
    setup_cancel = registry.get("projectSetup.cancel")
    assert setup_cancel.surfaces.rest.enabled and setup_cancel.surfaces.rest.browser_safe
    assert not setup_cancel.surfaces.mcp.enabled and not setup_cancel.surfaces.cli.enabled
    assert setup_cancel.grant_policy == "local-admin-console-write"


def test_operation_registry_filters_and_groups_operation_list() -> None:
    registry = build_operation_registry()

    actions = registry.list_out(category="action")
    assert [item.category for item in actions.items] == ["actions"] * len(actions.items)
    assert "action.list" in [item.name for item in actions.items]
    assert any(group.category == "actions" for group in actions.groups)

    queried = registry.list_out(query="workspace", mode="grouped")
    assert queried.items == []
    assert any("workspace.startSession" in group.operation_names for group in queried.groups)
    assert all(group.count == len(group.operation_names) for group in queried.groups)


def test_tracker_operations_include_agent_examples() -> None:
    registry = build_operation_registry()

    missing = [
        operation.name
        for operation in registry.all()
        if operation.name.startswith("tracker.") and not operation.examples
    ]

    assert missing == []
    assert registry.get("tracker.brief").examples[0].arguments["response_mode"] == "compact"
    assert "dry_run" in registry.get("tracker.createTicket").examples[0].arguments


def test_agent_communication_operations_include_when_to_use_guidance() -> None:
    registry = build_operation_registry()
    prefixes = ("agentRequest.", "communication", "ingressEndpoint.", "localAgentChat.")

    missing = [
        operation.name
        for operation in registry.all()
        if operation.name.startswith(prefixes) and not operation.when_to_use
    ]

    assert missing == []
    assert any("dry_run=true" in item for item in registry.get("communication.send").when_to_use)
    assert any("claim token" in item for item in registry.get("agentRequest.claim").when_to_use)


def test_pattern_operations_share_surfaces_and_readonly_provenance():
    registry = build_operation_registry()
    for verb in ("list", "get", "upsert", "delete"):
        spec = registry.get(f"pattern.{verb}")
        assert all(spec.surfaces.is_enabled(s) for s in ("mcp", "rest", "cli"))
        assert spec.surfaces.rest.browser_safe is True
        assert "project_id" not in spec.input_model.model_fields
        assert "source_label" not in spec.input_model.model_fields
        assert "bundled_id" not in spec.input_model.model_fields
        assert "ack" not in spec.effective_response_policy.allowed_modes
        assert spec.examples and spec.when_to_use
    assert registry.get("pattern.get").effective_response_policy.default_mode == "raw"
    assert registry.get("pattern.list").effective_response_policy.default_mode == "compact"
