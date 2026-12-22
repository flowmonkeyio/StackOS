"""Compatibility surface for communication platform operations."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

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

_LAZY_EXPORTS: dict[str, str] = {
    "_communication_target_out": ".utils",
    "_default_action_ref": ".utils",
    "_string_list": ".utils",
    "_target_action_defaults": ".utils",
    "communication_contact_list": ".records",
    "communication_contact_upsert": ".records",
    "communication_context_query": ".context",
    "communication_membership_list": ".records",
    "communication_membership_upsert": ".records",
    "communication_profile_account_usage": ".profiles",
    "communication_profile_get": ".profiles",
    "communication_profile_list": ".profiles",
    "communication_profile_upsert": ".profiles",
    "communication_route_list": ".records",
    "communication_route_upsert": ".records",
    "communication_surface_list": ".records",
    "communication_surface_upsert": ".records",
    "communication_target_list": ".records",
    "communication_target_resolve": ".records",
    "communication_target_upsert": ".records",
    "ingress_endpoint_configure": ".ingress",
    "ingress_endpoint_confirm_manual_update": ".ingress",
    "ingress_endpoint_refresh": ".ingress",
    "ingress_endpoint_routes": ".ingress",
    "ingress_endpoint_status": ".ingress",
    "ingress_endpoint_sync": ".ingress",
}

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

    from .context import communication_context_query as communication_context_query
    from .ingress import (
        ingress_endpoint_configure as ingress_endpoint_configure,
    )
    from .ingress import (
        ingress_endpoint_confirm_manual_update as ingress_endpoint_confirm_manual_update,
    )
    from .ingress import (
        ingress_endpoint_refresh as ingress_endpoint_refresh,
    )
    from .ingress import (
        ingress_endpoint_routes as ingress_endpoint_routes,
    )
    from .ingress import (
        ingress_endpoint_status as ingress_endpoint_status,
    )
    from .ingress import (
        ingress_endpoint_sync as ingress_endpoint_sync,
    )
    from .profiles import (
        communication_profile_account_usage as communication_profile_account_usage,
    )
    from .profiles import (
        communication_profile_get as communication_profile_get,
    )
    from .profiles import (
        communication_profile_list as communication_profile_list,
    )
    from .profiles import (
        communication_profile_upsert as communication_profile_upsert,
    )
    from .records import (
        communication_contact_list as communication_contact_list,
    )
    from .records import (
        communication_contact_upsert as communication_contact_upsert,
    )
    from .records import (
        communication_membership_list as communication_membership_list,
    )
    from .records import (
        communication_membership_upsert as communication_membership_upsert,
    )
    from .records import (
        communication_route_list as communication_route_list,
    )
    from .records import (
        communication_route_upsert as communication_route_upsert,
    )
    from .records import (
        communication_surface_list as communication_surface_list,
    )
    from .records import (
        communication_surface_upsert as communication_surface_upsert,
    )
    from .records import (
        communication_target_list as communication_target_list,
    )
    from .records import (
        communication_target_resolve as communication_target_resolve,
    )
    from .records import (
        communication_target_upsert as communication_target_upsert,
    )
    from .utils import (
        _communication_target_out as _communication_target_out,
    )
    from .utils import (
        _default_action_ref as _default_action_ref,
    )
    from .utils import (
        _string_list as _string_list,
    )
    from .utils import (
        _target_action_defaults as _target_action_defaults,
    )


def __getattr__(name: str) -> Any:
    if name == "httpx":
        import httpx

        globals()[name] = httpx
        return httpx
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name, __name__), name)
    globals()[name] = value
    return value
