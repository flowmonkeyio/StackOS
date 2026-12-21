"""Provider-neutral communication processing primitives."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stackos.communication_surface_bindings import (
        communication_surface_binding_external_id,
    )
    from stackos.communications.contracts import (
        CommunicationDecision,
        CommunicationProcessingResult,
        NormalizedInboundEvent,
        NormalizedResourcePatch,
        NormalizedResourceWrite,
    )
    from stackos.communications.policy import (
        CommunicationInteractionCheck,
        CommunicationPolicyEvent,
        CommunicationPolicyProfile,
        candidate_refs,
        config_nested,
        config_policy,
        config_refs,
        config_string_list,
        evaluate_inbound_event_allowlist,
        evaluate_inbound_policy,
    )
    from stackos.communications.processor import process_inbound_event
    from stackos.communications.profiles import (
        communication_profile_account_uses,
        communication_profile_binding_summary,
        communication_profile_record_by_key,
        communication_profile_ref,
        merged_provider_profile,
        normalize_communication_profile_facets,
        provider_facet,
        provider_ingress_enabled,
        validate_communication_profile_account_bindings,
        validate_communication_profile_ingress_ownership,
    )
    from stackos.communications.provider_ids import telegram_callback_button_external_id
    from stackos.communications.resources import communication_record_by_external_id

_LAZY_EXPORTS: dict[str, str] = {
    "communication_surface_binding_external_id": "stackos.communication_surface_bindings",
    "CommunicationDecision": "stackos.communications.contracts",
    "CommunicationProcessingResult": "stackos.communications.contracts",
    "NormalizedInboundEvent": "stackos.communications.contracts",
    "NormalizedResourcePatch": "stackos.communications.contracts",
    "NormalizedResourceWrite": "stackos.communications.contracts",
    "CommunicationInteractionCheck": "stackos.communications.policy",
    "CommunicationPolicyEvent": "stackos.communications.policy",
    "CommunicationPolicyProfile": "stackos.communications.policy",
    "candidate_refs": "stackos.communications.policy",
    "config_nested": "stackos.communications.policy",
    "config_policy": "stackos.communications.policy",
    "config_refs": "stackos.communications.policy",
    "config_string_list": "stackos.communications.policy",
    "evaluate_inbound_event_allowlist": "stackos.communications.policy",
    "evaluate_inbound_policy": "stackos.communications.policy",
    "process_inbound_event": "stackos.communications.processor",
    "communication_profile_account_uses": "stackos.communications.profiles",
    "communication_profile_binding_summary": "stackos.communications.profiles",
    "communication_profile_record_by_key": "stackos.communications.profiles",
    "communication_profile_ref": "stackos.communications.profiles",
    "merged_provider_profile": "stackos.communications.profiles",
    "normalize_communication_profile_facets": "stackos.communications.profiles",
    "provider_facet": "stackos.communications.profiles",
    "provider_ingress_enabled": "stackos.communications.profiles",
    "validate_communication_profile_account_bindings": "stackos.communications.profiles",
    "validate_communication_profile_ingress_ownership": "stackos.communications.profiles",
    "telegram_callback_button_external_id": "stackos.communications.provider_ids",
    "communication_record_by_external_id": "stackos.communications.resources",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "CommunicationDecision",
    "CommunicationInteractionCheck",
    "CommunicationPolicyEvent",
    "CommunicationPolicyProfile",
    "CommunicationProcessingResult",
    "NormalizedInboundEvent",
    "NormalizedResourcePatch",
    "NormalizedResourceWrite",
    "candidate_refs",
    "communication_profile_account_uses",
    "communication_profile_binding_summary",
    "communication_profile_record_by_key",
    "communication_profile_ref",
    "communication_record_by_external_id",
    "communication_surface_binding_external_id",
    "config_nested",
    "config_policy",
    "config_refs",
    "config_string_list",
    "evaluate_inbound_event_allowlist",
    "evaluate_inbound_policy",
    "merged_provider_profile",
    "normalize_communication_profile_facets",
    "process_inbound_event",
    "provider_facet",
    "provider_ingress_enabled",
    "telegram_callback_button_external_id",
    "validate_communication_profile_account_bindings",
    "validate_communication_profile_ingress_ownership",
]
