"""Operation specifications for communication platform operations."""

from __future__ import annotations

from stackos.mcp.contract import WriteEnvelope
from stackos.operations._helpers import lazy_handler
from stackos.operations.spec import (
    OperationExample,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import Page

from .schemas import (
    CommunicationContactListInput,
    CommunicationContactOut,
    CommunicationContactUpsertInput,
    CommunicationContextQueryInput,
    CommunicationContextQueryOut,
    CommunicationMembershipListInput,
    CommunicationMembershipOut,
    CommunicationMembershipUpsertInput,
    CommunicationProfileAccountUsageInput,
    CommunicationProfileAccountUsageOut,
    CommunicationProfileGetInput,
    CommunicationProfileListInput,
    CommunicationProfileOut,
    CommunicationProfileUpsertInput,
    CommunicationRouteListInput,
    CommunicationRouteOut,
    CommunicationRouteUpsertInput,
    CommunicationSurfaceListInput,
    CommunicationSurfaceOut,
    CommunicationSurfaceUpsertInput,
    CommunicationTargetListInput,
    CommunicationTargetOut,
    CommunicationTargetResolveInput,
    CommunicationTargetResolveOut,
    CommunicationTargetUpsertInput,
    IngressEndpointConfigureInput,
    IngressEndpointConfirmManualUpdateInput,
    IngressEndpointOut,
    IngressEndpointRefreshInput,
    IngressEndpointRoutesInput,
    IngressEndpointRoutesOut,
    IngressEndpointStatusInput,
    IngressEndpointStatusOut,
    IngressEndpointSyncInput,
    IngressEndpointSyncOut,
)


def _surfaces(name: str, command: str, *, browser_safe: bool = False) -> OperationSurfaces:
    return OperationSurfaces(
        mcp=OperationSurface(enabled=True),
        rest=OperationSurface(
            enabled=True,
            browser_safe=browser_safe,
            path=f"/api/v1/operations/{name}/call",
        ),
        cli=OperationSurface(enabled=True, command=command),
    )


def operation_specs() -> list[OperationSpec]:
    return [
        OperationSpec(
            name="ingressEndpoint.configure",
            summary="Configure one project-level public ingress endpoint.",
            input_model=IngressEndpointConfigureInput,
            output_model=WriteEnvelope[IngressEndpointOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress", "ingress_endpoint_configure"
            ),
            surfaces=_surfaces(
                "ingressEndpoint.configure",
                "ops call ingressEndpoint.configure",
                browser_safe=True,
            ),
            purpose=(
                "Use this setup operation to define the project public ingress base URL. "
                "The endpoint is provider-neutral; driver-specific details live only in "
                "driver_config and routes are derived from project communication profiles."
            ),
            when_to_use=(
                "A project needs provider webhook ingress routes derived from one public base URL.",
                "The operator changed deployment or local tunnel configuration.",
            ),
            prerequisites=(
                "Use driver=public-url for a deployed/reverse-proxied HTTPS host.",
                "Use driver=local-tunnel only for local development and keep provider "
                "settings in driver_config.",
                "Never store provider secrets in this resource.",
            ),
            returns=("A WriteEnvelope with the safe IngressEndpointOut record.",),
            examples=(
                OperationExample(
                    title="Configure deployed HTTPS ingress",
                    arguments={
                        "project_id": 1,
                        "driver": "public-url",
                        "public_base_url": "https://stackos.example.com",
                    },
                ),
                OperationExample(
                    title="Configure local tunnel discovery",
                    arguments={
                        "project_id": 1,
                        "driver": "local-tunnel",
                        "driver_config": {
                            "provider": "ngrok",
                            "discovery_url": "http://127.0.0.1:4040/api/endpoints",
                        },
                    },
                ),
            ),
            mutating=True,
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="ingressEndpoint.refresh",
            summary="Refresh the endpoint public URL from explicit input or driver discovery.",
            input_model=IngressEndpointRefreshInput,
            output_model=WriteEnvelope[IngressEndpointSyncOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress", "ingress_endpoint_refresh"
            ),
            surfaces=_surfaces(
                "ingressEndpoint.refresh",
                "ops call ingressEndpoint.refresh",
                browser_safe=True,
            ),
            purpose=(
                "Use this after a local tunnel or deployment URL changes. It stores one "
                "project public_base_url and can sync derived provider routes."
            ),
            when_to_use=(
                "A local tunnel URL rotated and StackOS should rediscover the public URL.",
                "A deployment URL was passed explicitly and provider route metadata should "
                "refresh from it.",
            ),
            prerequisites=("Configure ingressEndpoint first.",),
            returns=("A WriteEnvelope with endpoint, route, and provider sync status.",),
            examples=(
                OperationExample(
                    title="Refresh from local tunnel provider API",
                    arguments={"project_id": 1, "key": "default"},
                ),
            ),
            grant_policy="direct-setup-write",
            mutating=True,
        ),
        OperationSpec(
            name="ingressEndpoint.routes",
            summary="List provider webhook URLs derived from the current public ingress endpoint.",
            input_model=IngressEndpointRoutesInput,
            output_model=IngressEndpointRoutesOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress", "ingress_endpoint_routes"
            ),
            surfaces=_surfaces("ingressEndpoint.routes", "ops call ingressEndpoint.routes"),
            purpose="Use this to get exact provider webhook URLs without guessing.",
            when_to_use=(
                "An operator or setup agent needs exact webhook URLs to copy or verify.",
                "The agent is diagnosing route shape without changing provider state.",
                "A provider route says manual update is needed and the agent needs the "
                "affected provider/profile and copyable URL.",
            ),
            prerequisites=("Configure ingressEndpoint first.",),
            returns=("Endpoint metadata plus provider route URLs.",),
            examples=(OperationExample(title="List routes", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="ingressEndpoint.sync",
            summary="Sync the current ingress endpoint into provider profile route metadata.",
            input_model=IngressEndpointSyncInput,
            output_model=WriteEnvelope[IngressEndpointSyncOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress", "ingress_endpoint_sync"
            ),
            surfaces=_surfaces(
                "ingressEndpoint.sync",
                "ops call ingressEndpoint.sync",
                browser_safe=True,
            ),
            purpose=(
                "Use this after configuring profiles or public_base_url. It updates safe route "
                "metadata and reports any required provider-console update."
            ),
            when_to_use=(
                "Communication profiles or public_base_url changed and provider route "
                "metadata needs to catch up.",
                "The agent needs current provider routes and their required follow-up actions.",
            ),
            prerequisites=("Configure ingressEndpoint and communication profiles first.",),
            returns=("Updated routes and per-provider sync results.",),
            examples=(OperationExample(title="Sync routes", arguments={"project_id": 1}),),
            mutating=True,
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="ingressEndpoint.confirmManualUpdate",
            summary="Confirm one exact current Slack route was updated by the local operator.",
            input_model=IngressEndpointConfirmManualUpdateInput,
            output_model=WriteEnvelope[IngressEndpointStatusOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress",
                "ingress_endpoint_confirm_manual_update",
            ),
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=False),
                rest=OperationSurface(
                    enabled=True,
                    browser_safe=True,
                    path="/api/v1/operations/ingressEndpoint.confirmManualUpdate/call",
                ),
                cli=OperationSurface(
                    enabled=True,
                    command="ops call ingressEndpoint.confirmManualUpdate",
                ),
            ),
            purpose=(
                "Use this local-admin action only after the operator copied the exact current "
                "Slack route into both required provider fields."
            ),
            when_to_use=(
                "The Accounts or project Connectivity UI needs to clear one exact Slack "
                "manual-update warning after human confirmation.",
            ),
            prerequisites=(
                "The current route URL must match exactly.",
                "The local tunnel must be fresh when local-tunnel ingress is configured.",
                "Requires local-admin authority and is not agent-callable through MCP.",
            ),
            returns=("Updated ingress status with the exact URL attestation applied.",),
            examples=(
                OperationExample(
                    title="Confirm current Slack route",
                    arguments={
                        "project_id": 1,
                        "provider_key": "slack-bot",
                        "profile_key": "operator",
                        "ingress_url": "https://stackos.example.com/api/v1/ingress/slack/1/operator",
                    },
                ),
            ),
            mutating=True,
            grant_policy="local-admin-auth-write",
        ),
        OperationSpec(
            name="ingressEndpoint.status",
            summary="Inspect ingress endpoint readiness and provider route state.",
            input_model=IngressEndpointStatusInput,
            output_model=IngressEndpointStatusOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.ingress", "ingress_endpoint_status"
            ),
            surfaces=_surfaces("ingressEndpoint.status", "ops call ingressEndpoint.status"),
            purpose="Use this before telling an operator to ping Slack or Telegram.",
            when_to_use=(
                "An agent needs readiness diagnostics before testing inbound messages.",
                "A setup flow needs model-readable notes about missing endpoint or route state.",
                "The UI or an agent needs to identify which provider route requires a manual "
                "webhook update.",
            ),
            prerequisites=("Pass project_id.",),
            returns=("Configured/ready booleans, endpoint metadata, routes, and notes.",),
            examples=(OperationExample(title="Ingress status", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationProfile.upsert",
            summary="Create or update a provider-neutral communication profile.",
            input_model=CommunicationProfileUpsertInput,
            output_model=WriteEnvelope[CommunicationProfileOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.profiles",
                "communication_profile_upsert",
            ),
            surfaces=_surfaces(
                "communicationProfile.upsert",
                "ops call communicationProfile.upsert",
                browser_safe=True,
            ),
            purpose=(
                "Use this setup operation for the agent-facing identity and policy bundle "
                "that can span Telegram, Slack, local chat, SMTP, IMAP, and future transports. "
                "Provider-specific credentials and sends remain explicit provider actions."
            ),
            when_to_use=(
                "A project needs a safe actor identity for communication sends or replies.",
                "The agent is configuring provider-neutral policy, guidance, or safe "
                "provider facets for an actor.",
                "For a Telegram bot or user Account, an agent selects which chat surfaces "
                "and native update types are retained automatically.",
            ),
            prerequisites=(
                "Pass identity.display_name.",
                "Keep policy declarative; agents still decide work and provider calls.",
                "Use provider_facets only for safe provider refs, never tokens or secrets; "
                "each credential_ref must name a connected Account attached to this project.",
                "Set Slack provider_facets.slack-bot.ingress_enabled=false "
                "for outbound-only Account reuse. One inbound-enabled profile may own "
                "provider ingress for each Account.",
                "Do not pass ingress URLs, webhook host policy, ingress refs, or manual "
                "confirmation state; ingressEndpoint owns and derives those fields.",
                "Telegram retains no inbound updates by default. Set "
                "visibility_policy.allowed_surface_refs and allowed_update_types "
                "to opt in to selected chats and native TDLib updates.",
            ),
            returns=("A WriteEnvelope with the safe CommunicationProfileOut record.",),
            examples=(
                OperationExample(
                    title="Create support communication profile",
                    arguments={
                        "project_id": 1,
                        "key": "support",
                        "identity": {"display_name": "Support Agent"},
                    },
                ),
                OperationExample(
                    title="Retain new messages from one selected Telegram chat",
                    arguments={
                        "project_id": 1,
                        "key": "telegram-operator",
                        "identity": {"display_name": "Telegram Operator"},
                        "provider_facets": {"telegram": {"credential_ref": "cred_example"}},
                        "visibility_policy": {
                            "surface_mode": "allowlist",
                            "allowed_surface_refs": ["telegram-chat:123"],
                            "allowed_update_types": ["updateNewMessage"],
                            "store_non_trigger_messages": True,
                        },
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationProfile.get",
            summary="Get one provider-neutral communication profile.",
            input_model=CommunicationProfileGetInput,
            output_model=CommunicationProfileOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.profiles", "communication_profile_get"
            ),
            surfaces=_surfaces("communicationProfile.get", "ops call communicationProfile.get"),
            purpose="Use this to inspect safe profile identity, guidance, facets, and policy.",
            when_to_use=(
                "An agent knows the profile key and needs its safe policy/guidance fields.",
                "A routing failure should be diagnosed without exposing credentials.",
            ),
            prerequisites=("Pass project_id and key.",),
            returns=("One safe CommunicationProfileOut record.",),
            examples=(
                OperationExample(
                    title="Get profile",
                    arguments={"project_id": 1, "key": "support"},
                ),
            ),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationProfile.list",
            summary="List provider-neutral communication profiles.",
            input_model=CommunicationProfileListInput,
            output_model=Page[CommunicationProfileOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.profiles", "communication_profile_list"
            ),
            surfaces=_surfaces("communicationProfile.list", "ops call communicationProfile.list"),
            purpose=(
                "Use this during setup or routing diagnostics to discover communication profiles."
            ),
            when_to_use=(
                "An agent needs to choose a sending/reply profile.",
                "A setup flow needs to inspect which profile identities already exist.",
            ),
            prerequisites=("Pass project_id.",),
            returns=("A Page of safe CommunicationProfileOut records.",),
            examples=(OperationExample(title="List profiles", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationProfile.accountUsage",
            summary="List safe Account usage derived from communication profiles.",
            input_model=CommunicationProfileAccountUsageInput,
            output_model=CommunicationProfileAccountUsageOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.profiles",
                "communication_profile_account_usage",
            ),
            surfaces=_surfaces(
                "communicationProfile.accountUsage",
                "ops call communicationProfile.accountUsage",
            ),
            purpose=(
                "Use this read model to show exactly which project profiles use an Account "
                "and where provider-specific repair attention belongs."
            ),
            when_to_use=(
                "The Accounts UI needs a global local-admin usage projection.",
                "A project needs exact communication profile Account binding diagnostics.",
            ),
            prerequisites=(
                "Pass project_id for a project-scoped read; omit it only in local-admin "
                "Account inventory.",
            ),
            returns=("Safe profile-to-Account usage records with no credential payload.",),
            examples=(
                OperationExample(
                    title="List project communication Account usage",
                    arguments={"project_id": 1},
                ),
            ),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationSurface.upsert",
            summary="Create or update safe communication surface metadata.",
            input_model=CommunicationSurfaceUpsertInput,
            output_model=WriteEnvelope[CommunicationSurfaceOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_surface_upsert",
            ),
            surfaces=_surfaces(
                "communicationSurface.upsert",
                "ops call communicationSurface.upsert",
            ),
            purpose=(
                "Use this to register a Telegram chat, Slack channel/DM, email mailbox, "
                "or local chat surface with safe capability metadata."
            ),
            when_to_use=(
                "A communication channel, DM, mailbox, or local chat surface should become "
                "addressable in StackOS.",
                "The agent needs to store audience, purpose, capability, and data-scope "
                "guidance for future work.",
            ),
            prerequisites=(
                "Pass provider_key, surface_ref, kind, and profile_ref when more than one "
                "profile owns the provider.",
            ),
            returns=("A WriteEnvelope with CommunicationSurfaceOut.",),
            examples=(
                OperationExample(
                    title="Register Slack surface",
                    arguments={
                        "project_id": 1,
                        "surface_ref": "slack-channel:C123",
                        "provider_key": "slack-bot",
                        "profile_ref": "communication-profile:support",
                        "kind": "slack-channel",
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationSurface.list",
            summary="List safe communication surfaces.",
            input_model=CommunicationSurfaceListInput,
            output_model=Page[CommunicationSurfaceOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records", "communication_surface_list"
            ),
            surfaces=_surfaces("communicationSurface.list", "ops call communicationSurface.list"),
            purpose="Use this to inspect known channels, DMs, mailboxes, and local chat surfaces.",
            when_to_use=(
                "An agent needs to discover available communication surfaces before "
                "creating a target, route, or membership.",
                "A setup diagnostic should verify the project knows about a provider surface.",
            ),
            prerequisites=("Pass project_id. Optional filters are provider_key and kind.",),
            returns=("A Page of CommunicationSurfaceOut records.",),
            examples=(
                OperationExample(
                    title="List Slack surfaces",
                    arguments={"project_id": 1, "provider_key": "slack-bot"},
                ),
            ),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationContact.upsert",
            summary="Create or update a safe communication contact.",
            input_model=CommunicationContactUpsertInput,
            output_model=WriteEnvelope[CommunicationContactOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_contact_upsert",
            ),
            surfaces=_surfaces(
                "communicationContact.upsert",
                "ops call communicationContact.upsert",
            ),
            purpose=(
                "Use this to map people, customers, teams, bots, or organizations to safe "
                "provider refs without exposing provider tokens or credentials."
            ),
            when_to_use=(
                "A known person/team/customer needs a stable safe ref across providers.",
                "The agent wants to store external/customer refs for routing context "
                "without secrets.",
            ),
            prerequisites=("Pass key and display_name.",),
            returns=("A WriteEnvelope with CommunicationContactOut.",),
            examples=(
                OperationExample(
                    title="Create customer contact",
                    arguments={
                        "project_id": 1,
                        "key": "customer-acme",
                        "display_name": "Acme Inc.",
                        "kind": "organization",
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationContact.list",
            summary="List safe communication contacts.",
            input_model=CommunicationContactListInput,
            output_model=Page[CommunicationContactOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records", "communication_contact_list"
            ),
            surfaces=_surfaces("communicationContact.list", "ops call communicationContact.list"),
            purpose="Use this to discover safe cross-provider person/customer/team refs.",
            when_to_use=(
                "An agent needs to resolve a person, customer, team, bot, or organization "
                "before planning a communication flow.",
                "A setup audit needs to inspect known contacts without provider secrets.",
            ),
            prerequisites=("Pass project_id.",),
            returns=("A Page of CommunicationContactOut records.",),
            examples=(OperationExample(title="List contacts", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationMembership.upsert",
            summary="Create or update communication membership and permission state.",
            input_model=CommunicationMembershipUpsertInput,
            output_model=WriteEnvelope[CommunicationMembershipOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_membership_upsert",
            ),
            surfaces=_surfaces(
                "communicationMembership.upsert",
                "ops call communicationMembership.upsert",
            ),
            purpose=(
                "Use this to store whether a profile/contact/bot is joined, invited, removed, "
                "or unknown in a surface, with provider capability and scope diagnostics."
            ),
            when_to_use=(
                "The agent needs to record bot/profile/contact membership and permissions "
                "for a surface.",
                "Provider scope or write/read diagnostics should be attached to a surface.",
            ),
            prerequisites=("Pass surface_ref, member_ref, provider_key, and status.",),
            returns=("A WriteEnvelope with CommunicationMembershipOut.",),
            examples=(
                OperationExample(
                    title="Register bot channel membership",
                    arguments={
                        "project_id": 1,
                        "surface_ref": "slack-channel:C123",
                        "member_ref": "communication-profile:support",
                        "provider_key": "slack-bot",
                        "permissions": {"can_read": True, "can_write": True},
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationMembership.list",
            summary="List communication memberships and permission state.",
            input_model=CommunicationMembershipListInput,
            output_model=Page[CommunicationMembershipOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_membership_list",
            ),
            surfaces=_surfaces(
                "communicationMembership.list",
                "ops call communicationMembership.list",
            ),
            purpose="Use this to inspect where profiles, contacts, or bots can read/write.",
            when_to_use=(
                "An agent needs to check whether an actor/contact is known in a surface.",
                "A delivery setup flow needs membership or permission diagnostics.",
            ),
            prerequisites=("Pass project_id and optional surface/member/provider filters.",),
            returns=("A Page of CommunicationMembershipOut records.",),
            examples=(OperationExample(title="List memberships", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationTarget.upsert",
            summary="Create or update a named communication target.",
            input_model=CommunicationTargetUpsertInput,
            output_model=WriteEnvelope[CommunicationTargetOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_target_upsert",
            ),
            surfaces=_surfaces("communicationTarget.upsert", "ops call communicationTarget.upsert"),
            purpose=(
                "Use this setup operation to create named destinations such as internal-support "
                "or sergey-dm. Targets resolve to explicit provider action refs; they do not "
                "send messages or choose business behavior."
            ),
            when_to_use=(
                "A recurring destination should be addressed by a stable target key.",
                "A workflow or direct send needs policy-bound routing through communication.send.",
            ),
            prerequisites=("Pass provider_key and surface_ref.",),
            returns=("A WriteEnvelope with CommunicationTargetOut.",),
            examples=(
                OperationExample(
                    title="Register internal support target",
                    arguments={
                        "project_id": 1,
                        "key": "internal-support",
                        "provider_key": "slack-bot",
                        "surface_ref": "slack-channel:C123",
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationTarget.list",
            summary="List named communication targets.",
            input_model=CommunicationTargetListInput,
            output_model=Page[CommunicationTargetOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records", "communication_target_list"
            ),
            surfaces=_surfaces("communicationTarget.list", "ops call communicationTarget.list"),
            purpose="Use this to discover configured safe send destinations.",
            when_to_use=(
                "An agent needs to choose a named send destination.",
                "A setup audit needs to inspect which targets exist before testing delivery.",
            ),
            prerequisites=("Pass project_id.",),
            returns=("A Page of CommunicationTargetOut records.",),
            examples=(OperationExample(title="List targets", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationTarget.resolve",
            summary=(
                "Inspect target routing and policy without sending. "
                "Use communication.send or communication.reply for delivery."
            ),
            input_model=CommunicationTargetResolveInput,
            output_model=CommunicationTargetResolveOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.records",
                "communication_target_resolve",
            ),
            surfaces=_surfaces(
                "communicationTarget.resolve",
                "ops call communicationTarget.resolve",
            ),
            purpose=(
                "For diagnostics before sending, inspect static policy and routing defaults. "
                "Delivery evaluates current permissions independently."
            ),
            when_to_use=(
                "An agent wants to debug routing/policy for a target without sending.",
                "A setup flow needs to confirm which provider action/defaults a target will use.",
            ),
            prerequisites=("Create a communicationTarget first.",),
            returns=("Allowed/denied status plus explicit provider action ref and safe defaults.",),
            examples=(
                OperationExample(
                    title="Resolve internal support target",
                    arguments={
                        "project_id": 1,
                        "key": "internal-support",
                        "profile_ref": "communication-profile:support",
                    },
                ),
            ),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationRoute.upsert",
            summary="Create or update a static communication handoff route.",
            input_model=CommunicationRouteUpsertInput,
            output_model=WriteEnvelope[CommunicationRouteOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records", "communication_route_upsert"
            ),
            surfaces=_surfaces("communicationRoute.upsert", "ops call communicationRoute.upsert"),
            purpose=(
                "Use this to declare allowed cross-surface handoffs such as a customer "
                "Telegram issue to an internal Slack target. It never sends messages."
            ),
            when_to_use=(
                "A project needs a named policy route from one surface to another target.",
                "An agent handoff should be constrained by source surface, target, or profile.",
            ),
            prerequisites=("Pass source surfaces and target refs explicitly.",),
            returns=("A WriteEnvelope with CommunicationRouteOut.",),
            examples=(
                OperationExample(
                    title="Create customer issue route",
                    arguments={
                        "project_id": 1,
                        "key": "customer-issue-to-internal-support",
                        "source_surface_refs": ["telegram-chat:-1001"],
                        "target_refs": ["communication-target:internal-support"],
                    },
                ),
            ),
            grant_policy="direct-setup-write",
        ),
        OperationSpec(
            name="communicationRoute.list",
            summary="List static communication handoff routes.",
            input_model=CommunicationRouteListInput,
            output_model=Page[CommunicationRouteOut],
            handler=lazy_handler(
                "stackos.operations.communication_platform.records", "communication_route_list"
            ),
            surfaces=_surfaces("communicationRoute.list", "ops call communicationRoute.list"),
            purpose="Use this to inspect configured cross-surface handoff routes.",
            when_to_use=(
                "An agent needs to discover allowed handoff routes before notifying a team.",
                "A setup diagnostic should explain why a cross-surface handoff is or is not "
                "configured.",
            ),
            prerequisites=("Pass project_id and optional source/target/profile filters.",),
            returns=("A Page of CommunicationRouteOut records.",),
            examples=(OperationExample(title="List routes", arguments={"project_id": 1}),),
            mutating=False,
            grant_policy="direct-read",
        ),
        OperationSpec(
            name="communicationContext.query",
            summary=(
                "Read the latest matching stored messages in chronological order. "
                "Pass the oldest record_id as before_record_id to read earlier messages."
            ),
            input_model=CommunicationContextQueryInput,
            output_model=CommunicationContextQueryOut,
            handler=lazy_handler(
                "stackos.operations.communication_platform.context",
                "communication_context_query",
            ),
            surfaces=_surfaces("communicationContext.query", "ops call communicationContext.query"),
            purpose=(
                "Use this when an agent needs recent stored conversation context before "
                "deciding a workflow. It never fetches live provider history."
            ),
            when_to_use=(
                "An agent needs bounded stored message history for planning or reply context.",
                "The caller wants local StackOS communication records, not a live provider "
                "history fetch.",
            ),
            prerequisites=(
                "Pass bounded filters such as surface_ref, thread_ref, provider_key, or profile.",
                "Request only supported safe fields.",
            ),
            returns=("A compact list of selected message fields from stored StackOS records.",),
            examples=(
                OperationExample(
                    title="Read recent stored channel context",
                    arguments={
                        "project_id": 1,
                        "surface_ref": "slack-channel:C123",
                        "limit": 25,
                        "fields": ["message_ref", "sender_ref", "text_preview"],
                    },
                ),
            ),
            mutating=False,
            grant_policy="direct-read",
        ),
    ]
