"""MCP tests for scoped workflow/action readiness."""

from __future__ import annotations

import time

import pytest
from sqlmodel import Session, select

from stackos.auth_providers import AuthRepository
from stackos.db.models import Artifact, Credential, CredentialScope, ResourceRecord
from stackos.operations.auth_handlers import AccountTestInput
from stackos.repositories.resources import ResourceRepository

from .conftest import MCPClient


@pytest.mark.parametrize("response_mode", ["raw", "compact"])
def test_scoped_account_readiness_repairs_and_workflow_paths(
    mcp_client: MCPClient, seeded_project: dict, response_mode: str, httpx_mock
) -> None:
    project_id = seeded_project["data"]["id"]
    action_ref = "seo.ga4.properties.metadata.get"
    with Session(mcp_client.test_client.app.state.engine) as session:
        ref = (
            AuthRepository(session)
            .store_credential(
                provider_key="google-analytics",
                auth_method_key="oauth2_access_token",
                display_name="Readiness fixture",
                fields={"access_token": "readiness-fixture"},
                attach_project_id=project_id,
            )
            .data.credential_ref
        )

    def readiness() -> dict:
        out = mcp_client.call_tool_structured(
            "readiness.check",
            {"project_id": project_id, "action_ref": action_ref, "response_mode": response_mode},
        )
        return out.get("data", out)

    unknown = readiness()
    assert not unknown["execution_ready"]
    assert not unknown["required_providers_ready"]
    assert unknown["missing"][0]["code"] == "credential_scope_verification_required"
    assert unknown["missing"][0]["credential_refs"] == [ref]
    repair = unknown["next_steps"][0]
    assert repair["tool"] == "account.test"
    assert repair["arguments"]["credential_ref"] == ref
    AccountTestInput.model_validate(repair["arguments"])
    assert "not connected" not in repair["reason"]

    httpx_mock.add_response(
        url="https://oauth2.googleapis.com/tokeninfo?access_token=readiness-fixture",
        json={"scope": "openid", "expires_in": "3600", "exp": str(int(time.time()) + 3600)},
    )
    httpx_mock.add_response(
        url="https://analyticsadmin.googleapis.com/v1beta/accountSummaries?pageSize=1",
        json={"accountSummaries": []},
    )
    verified = mcp_client.call_tool_structured(repair["tool"], repair["arguments"])
    assert verified["data"]["ok"]
    insufficient = readiness()
    assert not insufficient["execution_ready"]
    assert insufficient["missing"][0]["code"] == "credential_scopes_missing"
    assert insufficient["next_steps"][0]["tool"] == "provider.describe"
    setup = insufficient["next_steps"][0]
    assert setup["arguments"] == {"key": "google-analytics"}
    provider = mcp_client.call_tool_structured(setup["tool"], setup["arguments"])
    assert provider.get("data", provider)["key"] == "google-analytics"

    for variant in ("required", "optional", "alternative"):
        contract = {"key": "analytics", "action": action_ref, "optional": variant == "optional"}
        contracts = [contract]
        if variant == "alternative":
            contract.update(route_group="source", route_key="analytics")
            contracts.append(
                {
                    "key": "public",
                    "action": "utils.sitemap.fetch",
                    "route_group": "source",
                    "route_key": "public",
                }
            )
        workflow = _project_workflow_readiness(
            mcp_client,
            project_id,
            contracts,
            response_mode=response_mode,
            key=f"company.scope-readiness-{variant}",
        )
        assert workflow["execution_ready"] is (variant != "required")
        assert bool(workflow["missing"]) is (variant == "required")

    with Session(mcp_client.test_client.app.state.engine) as session:
        credential = session.exec(select(Credential).where(Credential.credential_ref == ref)).one()
        session.add(
            CredentialScope(
                credential_id=credential.id,
                scope="https://www.googleapis.com/auth/analytics.readonly",
            )
        )
        session.commit()
    assert readiness()["execution_ready"]


def _project_workflow_readiness(
    mcp_client: MCPClient,
    project_id: int,
    contracts: list[dict],
    *,
    response_mode: str = "raw",
    key: str = "company.action-readiness",
) -> dict:
    saved = mcp_client.call_tool_structured(
        "workflowTemplate.save",
        {
            "project_id": project_id,
            "template_json": {
                "schema_version": "stackos.workflow-template.v1",
                "key": key,
                "name": "Company action readiness",
                "version": "0.1.0",
                "action_contracts": contracts,
                "steps": [
                    {
                        "id": "fetch",
                        "title": "Fetch source",
                        "action_refs": [contract["key"] for contract in contracts],
                    }
                ],
            },
        },
    )
    assert saved["data"]["summary"]["source"] == "project"
    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": key,
            "source": "project",
            "response_mode": response_mode,
        },
    )
    return readiness.get("data", readiness)


@pytest.mark.parametrize("response_mode", ["raw", "compact"])
@pytest.mark.parametrize(
    ("action_ref", "code", "structurally_ready"),
    [
        ("mistyped.provider.read", "action_not_found", False),
        ("utils.missing.read", "action_not_found", False),
        (None, "action_unresolved", True),
    ],
)
def test_project_workflow_required_unresolved_actions_block_execution(
    mcp_client: MCPClient,
    seeded_project: dict,
    action_ref: str | None,
    code: str,
    structurally_ready: bool,
    response_mode: str,
) -> None:
    readiness = _project_workflow_readiness(
        mcp_client,
        seeded_project["data"]["id"],
        [{"key": "fetch_source", "action": action_ref, "capability": "source.read"}],
        response_mode=response_mode,
    )

    assert readiness["workflow"]["plugin_slug"] is None
    assert readiness["execution_ready"] is False
    assert readiness["required_providers_ready"] is False
    assert readiness["structurally_ready"] is structurally_ready
    first = readiness["next_steps"][0]
    assert first["tool"] == (
        "runPlan.validate" if structurally_ready else "workflowTemplate.describe"
    )
    assert first["arguments"]["source"] == "project"
    assert len(readiness["actions"]) == 1
    action = readiness["actions"][0]
    assert action["contract_key"] == "fetch_source"
    assert action["action_ref"] == action_ref
    assert action["executable"] is False
    assert action["availability_status"] == code
    assert readiness["missing"][0]["code"] == code
    assert readiness["missing"][0]["required_for"] == "execution"
    assert readiness["missing"][0]["next_tool"] == "action.list"
    assert "fetch_source" in readiness["missing"][0]["message"]
    assert readiness["warnings"] or action_ref is not None
    assert not any(step["tool"] == "connection.list" for step in readiness["next_steps"])


@pytest.mark.parametrize("route", [False, True])
@pytest.mark.parametrize("action_ref", ["mistyped.provider.read", "utils.missing.read", None])
def test_project_workflow_optional_unresolved_actions_remain_visible_without_blocking(
    mcp_client: MCPClient,
    seeded_project: dict,
    action_ref: str | None,
    route: bool,
) -> None:
    readiness = _project_workflow_readiness(
        mcp_client,
        seeded_project["data"]["id"],
        [
            {
                "key": "optional_source",
                "action": action_ref,
                "optional": True,
                **({"route_group": "source", "route_key": "provider"} if route else {}),
            }
        ],
    )

    assert readiness["execution_ready"] is True
    assert readiness["structurally_ready"] is True
    assert readiness["missing"] == []
    action = readiness["actions"][0]
    assert action["contract_key"] == "optional_source"
    assert action["executable"] is False
    assert action["missing"][0]["required_for"] == (
        "optional_route:source:provider" if route else "optional_action_execution"
    )
    if route:
        assert readiness["route_groups"][0]["required"] is False
        assert readiness["route_groups"][0]["execution_ready"] is False


@pytest.mark.parametrize("action_ref", ["mistyped.provider.read", None])
@pytest.mark.parametrize("same_route", [True, False])
def test_project_workflow_unresolved_route_retains_choose_one_semantics(
    mcp_client: MCPClient,
    seeded_project: dict,
    action_ref: str | None,
    same_route: bool,
) -> None:
    readiness = _project_workflow_readiness(
        mcp_client,
        seeded_project["data"]["id"],
        [
            {
                "key": "public_source",
                "action": "utils.sitemap.fetch",
                "route_group": "source",
                "route_key": "public",
            },
            {
                "key": "unresolved_source",
                "action": action_ref,
                "route_group": "source",
                "route_key": "public" if same_route else "provider",
            },
        ],
    )

    assert readiness["execution_ready"] is not same_route
    assert len(readiness["actions"]) == 2
    group = readiness["route_groups"][0]
    assert group["execution_ready"] is not same_route
    assert group["available_route_keys"] == ([] if same_route else ["public"])
    unresolved = next(
        action for action in readiness["actions"] if action["contract_key"] == "unresolved_source"
    )
    assert unresolved["missing"][0]["required_for"] == (
        "route_option:source:public" if same_route else "alternative_route_not_selected"
    )
    if same_route:
        assert readiness["missing"][0]["code"] == "no_executable_route"
        assert not any(step["tool"] == "connection.list" for step in readiness["next_steps"])
    else:
        assert readiness["missing"] == []
    unresolved_route = next(
        route
        for route in group["routes"]
        if route["route_key"] == ("public" if same_route else "provider")
    )
    assert unresolved_route["missing"][0]["code"] == (
        "action_unresolved" if action_ref is None else "action_not_found"
    )


def test_readiness_check_reports_ready_no_auth_action(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "action_ref": "utils.sitemap.fetch",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "action"
    assert "ready" not in readiness
    assert readiness["structurally_ready"] is True
    assert readiness["context_status"] == "ready"
    assert readiness["required_providers_ready"] is True
    assert readiness["execution_ready"] is True
    assert readiness["missing"] == []
    assert readiness["action"]["action_ref"] == "utils.sitemap.fetch"
    assert [step["tool"] for step in readiness["next_steps"]] == [
        "action.validate",
        "action.run",
    ]


def test_readiness_check_accepts_advertised_raw_response_mode(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "action_ref": "utils.sitemap.fetch",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "action"
    assert "ready" not in readiness
    assert readiness["actions"][0]["action_ref"] == "utils.sitemap.fetch"


def test_readiness_check_reports_scoped_action_missing_setup(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "action_ref": "utils.image.generate",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "action"
    assert "ready" not in readiness
    assert readiness["execution_ready"] is False
    missing_codes = {item["code"] for item in readiness["missing"]}
    assert {"credential_required", "budget_required"} <= missing_codes
    credential = next(
        item for item in readiness["missing"] if item["code"] == "credential_required"
    )
    assert credential["provider_key"] == "openai-images"
    assert credential["ui_url"].endswith(
        f"/projects/{project_id}/connections?provider_key=openai-images"
    )
    assert credential["setup"]["local_setup_url"].endswith(
        f"/projects/{project_id}/connections?provider_key=openai-images"
    )
    assert credential["setup"]["credential_url"] == "https://platform.openai.com/api-keys"
    assert credential["setup"]["signup_url"] == "https://platform.openai.com/signup"
    assert credential["setup"]["docs_url"].endswith("/image-generation")
    assert readiness["next_steps"][0]["setup"]["credential_url"] == (
        "https://platform.openai.com/api-keys"
    )
    assert readiness["next_steps"][0]["arguments"]["provider_key"] == "openai-images"


@pytest.mark.parametrize("mode", ["compact", "raw"])
def test_workflow_readiness_checks_only_selected_project_sources(
    mcp_client: MCPClient, seeded_project: dict, mode: str
) -> None:
    project = seeded_project["data"]["id"]
    call = mcp_client.call_tool_structured
    other = call(
        "project.create",
        {"slug": "other-project", "name": "Other", "domain": "other.example", "locale": "en-US"},
    )["data"]["id"]
    with Session(mcp_client.test_client.app.state.engine) as session:
        resource = ResourceRepository(session).get_resource(key="learning", plugin_slug="core")
        for owner, rid, aid in [(project, 10, 11), (other, 20, 21)]:
            session.add(
                ResourceRecord(
                    id=rid,
                    project_id=owner,
                    resource_id=resource.id,
                    data_json={"body": "private-body"},
                )
            )
            session.add(
                Artifact(
                    id=aid,
                    project_id=owner,
                    kind="document",
                    uri="file:///private-body",
                    status="draft",
                )
            )
        session.commit()

    scope = {"project_id": project, "workflow_key": "branding.content-production"}
    own = f"urn:stackos:project:{project}"
    foreign = f"urn:stackos:project:{other}"
    selected = {
        "project_guidance": {
            "profile_ref": f"{own}:resource:10",
            "guide_ref": f"{own}:artifact:11",
        },
        "unrelated": {
            "text": f"{own}:resource:500",
            "link_ref": "https://invalid.example/opaque",
            "opaque_ref": "resource:example",
            "nested": {"another_ref": f"{own}:artifact:501"},
        },
    }

    def check(enabled: bool) -> dict:
        saved = call(
            "workflowExtension.upsert",
            {**scope, "enabled": enabled, "selected_context_json": selected},
        )
        assert saved["ok"]
        result = call("readiness.check", {**scope, "response_mode": mode})
        result = result.get("data", result)
        assert result["structurally_ready"] and result["required_providers_ready"]
        assert not result["execution_ready"]
        assert "private-body" not in str(result)
        return result

    present = check(True)
    assert present["context_status"] == "not_evaluated" and not present["missing"]
    selected["additional"] = {
        "profile_ref": f"{own}:resource:20",
        "guide_ref": f"{own}:artifact:21",
        "missing_ref": f"{own}:resource:99",
        "foreign_ref": f"{foreign}:artifact:11",
    }
    disabled = check(False)
    assert disabled["context_status"] == "not_evaluated" and not disabled["missing"]
    missing = check(True)
    assert missing["context_status"] == "missing"
    assert any(
        "approval" in warning and "not evaluated" in warning for warning in missing["warnings"]
    )
    assert sorted(item["source_ref"] for item in missing["missing"]) == sorted(
        selected["additional"].values()
    )
    assert {item["next_tool"] for item in missing["missing"]} == {"workflowExtension.get"}
    next_steps = {item["tool"]: item["arguments"] for item in missing["next_steps"]}
    assert set(next_steps) == {"workflowExtension.get", "runPlan.validate"}
    assert next_steps["workflowExtension.get"] == {**scope, "response_mode": "raw"}
    fetched = call("workflowExtension.get", next_steps["workflowExtension.get"])
    assert fetched["extension"]["selected_context_json"] == selected


def test_readiness_check_keeps_engineering_workflow_usable_without_provider_noise(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "engineering.tracked-delivery",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "workflow"
    assert "ready" not in readiness
    assert readiness["structurally_ready"] is True
    assert readiness["context_status"] == "not_evaluated"
    assert readiness["required_providers_ready"] is True
    assert readiness["execution_ready"] is False
    assert readiness["missing"] == []
    assert readiness["workflow"]["workflow_key"] == "engineering.tracked-delivery"
    assert "planning" in readiness["workflow"]["required_agent_roles"]
    assert readiness["next_steps"][0]["tool"] == "runPlan.validate"


def test_readiness_check_keeps_website_seo_public_baseline_without_optional_providers(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "seo.website-analysis",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "workflow"
    assert readiness["structurally_ready"] is True
    assert readiness["required_providers_ready"] is True
    assert readiness["missing"] == []
    assert readiness["workflow"]["workflow_key"] == "seo.website-analysis"
    public_actions = {
        item["action_ref"]: item for item in readiness["actions"] if item.get("action_ref")
    }
    assert public_actions["utils.web.read"]["executable"] is True
    assert public_actions["utils.sitemap.fetch"]["executable"] is True


def test_readiness_check_branding_content_optional_image_repair_setup(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "branding.content-production",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "workflow"
    assert "ready" not in readiness
    assert readiness["context_status"] == "not_evaluated"
    assert readiness["required_providers_ready"] is True
    assert readiness["execution_ready"] is False
    assert readiness["workflow"]["workflow_key"] == "branding.content-production"
    refs = {item["action_ref"] for item in readiness["actions"]}
    assert "utils.image.generate" in refs
    assert readiness["missing"] == []
    image_action = next(
        item for item in readiness["actions"] if item["provider_key"] == "openai-images"
    )
    assert {item["required_for"] for item in image_action["missing"]} == {
        "optional_action_execution"
    }


def test_readiness_check_deferred_branding_action_points_to_action_describe(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "action_ref": "branding.publish.x",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "action"
    assert "ready" not in readiness
    assert readiness["execution_ready"] is False
    missing = readiness["missing"][0]
    assert missing["code"] == "execution_mode_not_directly_executable"
    assert missing["action_ref"] == "branding.publish.x"
    assert missing["setup"]["provider_key"] == "x-api"
    assert missing["setup"]["console_url"] == "https://developer.x.com/en/portal/dashboard"
    assert missing["ui_url"].endswith(f"/projects/{project_id}/connections?provider_key=x-api")
    assert readiness["next_steps"][0]["tool"] == "action.describe"
    assert readiness["next_steps"][0]["arguments"] == {
        "project_id": project_id,
        "action_ref": "branding.publish.x",
    }
    assert readiness["next_steps"][0]["setup"]["provider_key"] == "x-api"


def test_readiness_check_branding_content_optional_image_setup(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "branding.content-production",
            "response_mode": "raw",
        },
    )

    image_action = next(
        item for item in readiness["actions"] if item.get("action_ref") == "utils.image.generate"
    )
    image_missing = image_action["missing"]
    assert "ready" not in readiness
    assert readiness["context_status"] == "not_evaluated"
    assert readiness["required_providers_ready"] is True
    assert readiness["execution_ready"] is False
    assert {item["code"] for item in image_missing} == {"credential_required", "budget_required"}
    credential_missing = next(
        item for item in image_missing if item["code"] == "credential_required"
    )
    assert credential_missing["required_for"] == "optional_action_execution"
    assert credential_missing["setup"]["provider_key"] == "openai-images"


def test_readiness_check_reports_customer_support_workflow_slack_setup(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "communications.customer-feedback-intake",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "workflow"
    assert "ready" not in readiness
    assert readiness["execution_ready"] is False
    assert readiness["workflow"]["workflow_key"] == "communications.customer-feedback-intake"
    assert (
        "communications-customer-feedback-intake" in readiness["workflow"]["required_agent_roles"]
    )
    providers = {item["provider_key"] for item in readiness["missing"]}
    assert providers == {"slack-bot"}
    required_providers = {
        item["provider_key"]
        for item in readiness["missing"]
        if item["required_for"] == "action_execution"
    }
    assert required_providers == {"slack-bot"}
    telegram_action = next(
        item for item in readiness["actions"] if item["provider_key"] == "telegram"
    )
    assert {item["required_for"] for item in telegram_action["missing"]} == {
        "optional_action_execution"
    }
    assert readiness["next_steps"][0]["tool"] == "runPlan.validate"


def test_readiness_check_reports_only_selected_workflow_provider_gaps(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "seo.keyword-research",
            "response_mode": "raw",
        },
    )

    assert readiness["scope"] == "workflow"
    assert "ready" not in readiness
    assert readiness["execution_ready"] is False
    providers = {item["provider_key"] for item in readiness["missing"]}
    assert providers == set()
    assert "openai-images" not in providers
    dataforseo_actions = [
        item for item in readiness["actions"] if item["provider_key"] == "dataforseo"
    ]
    assert {"seo.keyword.research", "seo.serp.analyze"} == {
        item["action_ref"] for item in dataforseo_actions
    }
    assert {
        missing["required_for"] for action in dataforseo_actions for missing in action["missing"]
    } == {"optional_action_execution"}
    ahrefs_action = next(item for item in readiness["actions"] if item["provider_key"] == "ahrefs")
    assert {item["required_for"] for item in ahrefs_action["missing"]} == {
        "optional_action_execution"
    }
    assert readiness["next_steps"][0]["tool"] == "runPlan.validate"
    assert len(readiness["next_steps"]) == 1


def test_readiness_check_treats_media_providers_as_choose_one_routes(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "media-buying.campaign-launch",
            "response_mode": "raw",
        },
    )
    readiness = readiness.get("data", readiness)

    assert "ready" not in readiness
    assert readiness["required_providers_ready"] is False
    assert readiness["execution_ready"] is False
    assert len(readiness["route_groups"]) == 1
    group = readiness["route_groups"][0]
    assert group["route_group"] == "campaign_launch"
    assert group["required"] is True
    assert group["execution_ready"] is False
    assert {route["route_key"] for route in group["routes"]} == {
        "meta_ads",
        "google_ads",
        "taboola",
        "custom_media_tool",
    }
    route_blocker = next(
        item for item in readiness["missing"] if item["code"] == "no_executable_route"
    )
    assert "one executable route" in route_blocker["message"]
    assert [item for item in readiness["missing"] if item.get("provider_key") is not None] == []


def test_readiness_compact_response_preserves_dimensions_and_route_choices(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "media-buying.campaign-launch",
        },
    )
    readiness = readiness.get("data", readiness)

    assert "ready" not in readiness
    assert readiness["structurally_ready"] is True
    assert readiness["context_status"] == "not_evaluated"
    assert readiness["required_providers_ready"] is False
    assert readiness["execution_ready"] is False
    assert readiness["route_groups"][0]["route_group"] == "campaign_launch"
    assert readiness["route_groups"][0]["required"] is True
    assert {route["route_key"] for route in readiness["route_groups"][0]["routes"]} == {
        "meta_ads",
        "google_ads",
        "taboola",
        "custom_media_tool",
    }
    assert all(action.get("setup") is None for action in readiness["actions"])
    assert all(
        missing.get("setup") is None
        for action in readiness["actions"]
        for missing in action["missing"]
    )
    assert "docs_url" not in str(readiness)


def test_readiness_optional_routes_do_not_block_prepare_only_workflows(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "media-buying.performance-diagnosis",
            "response_mode": "raw",
        },
    )

    assert readiness["required_providers_ready"] is True
    assert readiness["execution_ready"] is False
    assert readiness["missing"] == []
    group = readiness["route_groups"][0]
    assert group["route_group"] == "metric_source"
    assert group["required"] is False
    assert group["execution_ready"] is False
    assert all(
        missing["required_for"].startswith("optional_route:")
        for action in readiness["actions"]
        for missing in action["missing"]
    )


def test_readiness_gtm_and_communications_expose_provider_choices(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    research = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "gtm.account-research",
            "response_mode": "raw",
        },
    )
    outbound = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "communications.outbound-notification",
            "response_mode": "raw",
        },
    )

    research_group = research["route_groups"][0]
    assert research_group["route_group"] == "research_source"
    assert research_group["required"] is True
    assert {route["route_key"] for route in research_group["routes"]} == {
        "jina",
        "firecrawl",
    }
    assert research_group["execution_ready"] is True
    assert research["required_providers_ready"] is True
    assert research["missing"] == []

    outbound_group = outbound["route_groups"][0]
    assert outbound_group["route_group"] == "delivery_channel"
    assert outbound_group["required"] is True
    assert {route["route_key"] for route in outbound_group["routes"]} == {
        "email",
        "telegram",
        "slack",
    }


def test_readiness_check_resolves_cross_plugin_utility_action_contracts(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    gtm = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "gtm.account-research",
            "response_mode": "raw",
        },
    )
    media = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "media-buying.creative-variant-generation",
            "response_mode": "raw",
        },
    )

    gtm_refs = {item["action_ref"] for item in gtm["actions"]}
    media_refs = {item["action_ref"] for item in media["actions"]}
    assert "utils.web.read" in gtm_refs
    assert "utils.web.scrape" in gtm_refs
    assert "gtm.web.read" not in gtm_refs
    assert "utils.image.generate" in media_refs
    assert "media-buying.image.generate" not in media_refs
    assert all(item["code"] != "action_not_found" for item in gtm["missing"])
    assert all(item["code"] != "action_not_found" for item in media["missing"])


def test_readiness_check_marketing_campaign_scopes_concrete_optional_video_actions(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    readiness = mcp_client.call_tool_structured(
        "readiness.check",
        {
            "project_id": project_id,
            "workflow_key": "marketing.campaign-production",
            "response_mode": "raw",
        },
    )

    refs = {item["action_ref"] for item in readiness["actions"]}
    providers = {item["provider_key"] for item in readiness["missing"]}
    assert {
        "utils.image.generate",
        "utils.image.edit",
        "utils.google.video.generate",
        "utils.byteplus.video.generate",
        "utils.alibaba.video.generate",
        "utils.kling.video.generate",
        "utils.xai.video.generate",
    } <= refs
    assert providers == {"openai-images"}
    assert "utils.video.generate" not in refs
    video_missing = [
        missing
        for action in readiness["actions"]
        if (action.get("action_ref") or "").endswith(".video.generate")
        for missing in action["missing"]
    ]
    assert video_missing
    assert {item["required_for"] for item in video_missing} == {"optional_action_execution"}
    assert all(item["code"] != "action_not_found" for item in readiness["missing"])
    assert readiness["next_steps"][0]["tool"] == "runPlan.validate"
