"""Compatibility surface for communication platform operations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .context import communication_context_query
from .ingress import (
    ingress_endpoint_configure,
    ingress_endpoint_confirm_manual_update,
    ingress_endpoint_refresh,
    ingress_endpoint_routes,
    ingress_endpoint_status,
    ingress_endpoint_sync,
)
from .profiles import (
    communication_profile_account_usage,
    communication_profile_get,
    communication_profile_list,
    communication_profile_upsert,
)
from .records import (
    communication_contact_list,
    communication_contact_upsert,
    communication_membership_list,
    communication_membership_upsert,
    communication_route_list,
    communication_route_upsert,
    communication_surface_list,
    communication_surface_upsert,
    communication_target_list,
    communication_target_resolve,
    communication_target_upsert,
)
from .schemas import (
    CommunicationContactListInput,
    CommunicationContactOut,
    CommunicationContactUpsertInput,
    CommunicationContextMessageOut,
    CommunicationContextQueryInput,
    CommunicationContextQueryOut,
    CommunicationMembershipListInput,
    CommunicationMembershipOut,
    CommunicationMembershipUpsertInput,
    CommunicationProfileAccountUsageInput,
    CommunicationProfileAccountUsageOut,
    CommunicationProfileAccountUseOut,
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
    IngressRouteOut,
)
from .specs import operation_specs
from .utils import (
    _communication_target_out,
    _default_action_ref,
    _string_list,
    _target_action_defaults,
)

__all__ = [
    "CommunicationContactListInput",
    "CommunicationContactOut",
    "CommunicationContactUpsertInput",
    "CommunicationContextMessageOut",
    "CommunicationContextQueryInput",
    "CommunicationContextQueryOut",
    "CommunicationMembershipListInput",
    "CommunicationMembershipOut",
    "CommunicationMembershipUpsertInput",
    "CommunicationProfileAccountUsageInput",
    "CommunicationProfileAccountUsageOut",
    "CommunicationProfileAccountUseOut",
    "CommunicationProfileGetInput",
    "CommunicationProfileListInput",
    "CommunicationProfileOut",
    "CommunicationProfileUpsertInput",
    "CommunicationRouteListInput",
    "CommunicationRouteOut",
    "CommunicationRouteUpsertInput",
    "CommunicationSurfaceListInput",
    "CommunicationSurfaceOut",
    "CommunicationSurfaceUpsertInput",
    "CommunicationTargetListInput",
    "CommunicationTargetOut",
    "CommunicationTargetResolveInput",
    "CommunicationTargetResolveOut",
    "CommunicationTargetUpsertInput",
    "IngressEndpointConfigureInput",
    "IngressEndpointConfirmManualUpdateInput",
    "IngressEndpointOut",
    "IngressEndpointRefreshInput",
    "IngressEndpointRoutesInput",
    "IngressEndpointRoutesOut",
    "IngressEndpointStatusInput",
    "IngressEndpointStatusOut",
    "IngressEndpointSyncInput",
    "IngressEndpointSyncOut",
    "IngressRouteOut",
    "_communication_target_out",
    "_default_action_ref",
    "_string_list",
    "_target_action_defaults",
    "communication_contact_list",
    "communication_contact_upsert",
    "communication_context_query",
    "communication_membership_list",
    "communication_membership_upsert",
    "communication_profile_account_usage",
    "communication_profile_get",
    "communication_profile_list",
    "communication_profile_upsert",
    "communication_route_list",
    "communication_route_upsert",
    "communication_surface_list",
    "communication_surface_upsert",
    "communication_target_list",
    "communication_target_resolve",
    "communication_target_upsert",
    "httpx",
    "ingress_endpoint_configure",
    "ingress_endpoint_confirm_manual_update",
    "ingress_endpoint_refresh",
    "ingress_endpoint_routes",
    "ingress_endpoint_status",
    "ingress_endpoint_sync",
    "operation_specs",
]

if TYPE_CHECKING:
    import httpx as httpx


def __getattr__(name: str) -> Any:
    if name == "httpx":
        import httpx

        globals()[name] = httpx
        return httpx
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
