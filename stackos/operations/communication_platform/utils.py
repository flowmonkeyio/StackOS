"""Shared validation, resource lookup, and response shaping helpers."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal

from sqlmodel import Session, col, select

from stackos.communications import communication_profile_binding_summary, communication_profile_ref
from stackos.db.models import Plugin, Resource, ResourceRecord
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.repositories.base import ValidationError
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.resources import ResourceRepository
from stackos.workflows.run_plan_schema import find_run_plan_secret_paths

from .constants import _CONTEXT_ALLOWED_FIELDS, _PROFILE_KEY_RE
from .schemas import (
    CommunicationContactOut,
    CommunicationMembershipOut,
    CommunicationProfileOut,
    CommunicationRouteOut,
    CommunicationSurfaceOut,
    CommunicationTargetOut,
)


def _utcnow_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _require_project(session: Session | ExecutionContext, project_id: int) -> None:
    ProjectRepository(session).get(project_id)


def _validate_profile_key(value: str) -> None:
    if not _PROFILE_KEY_RE.fullmatch(value.strip()):
        raise ValidationError("communication keys must be 1-80 chars of letters, numbers, _, or -")


def _validate_provider_key(value: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", value.strip()):
        raise ValidationError("provider_key must be a stable provider key")


def _validate_ref(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 240:
        raise ValidationError(f"{label} must be a non-empty ref up to 240 chars")


def _validate_identity(value: dict[str, Any]) -> None:
    display_name = value.get("display_name")
    if not isinstance(display_name, str) or not display_name.strip():
        raise ValidationError("identity.display_name is required")


def _validate_no_setup_secrets(operation: str, fields: dict[str, Any]) -> None:
    paths = find_run_plan_secret_paths(fields)
    if paths:
        raise ValidationError(
            f"{operation} setup fields must not contain secrets; use auth profiles "
            "or opaque credential_ref values: " + ", ".join(paths[:8])
        )


def _communication_profile_ref(key: str) -> str:
    return communication_profile_ref(key)


def _communication_target_ref(key: str) -> str:
    return f"communication-target:{key.strip()}"


def _communication_contact_ref(key: str) -> str:
    return f"communication-contact:{key.strip()}"


def _communication_route_ref(key: str) -> str:
    return f"communication-route:{key.strip()}"


def _normalize_profile_ref(value: str) -> str:
    raw = value.strip()
    if raw.startswith("communication-profile:"):
        return raw
    return _communication_profile_ref(raw)


def _membership_ref(surface_ref: str, member_ref: str) -> str:
    return f"communication-membership:{surface_ref.strip()}:{member_ref.strip()}"


def _record_by_resource_external_id(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    resource_key: str,
    external_id: str,
) -> ResourceRecord | None:
    raw_session, ctx = resolve_session_and_context(session)
    target: Session | ExecutionContext = ctx if ctx is not None else raw_session
    ResourceRepository(target).list_resources(
        plugin_slug="communications",
        project_id=project_id,
    )
    return raw_session.exec(
        select(ResourceRecord)
        .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
        .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
        .where(
            col(ResourceRecord.project_id) == project_id,
            col(ResourceRecord.external_id) == external_id,
            col(Resource.key) == resource_key,
            col(Plugin.slug) == "communications",
        )
    ).first()


def _resource_records(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    resource_key: str,
) -> list[ResourceRecord]:
    raw_session, ctx = resolve_session_and_context(session)
    target: Session | ExecutionContext = ctx if ctx is not None else raw_session
    ResourceRepository(target).list_resources(plugin_slug="communications", project_id=project_id)
    return list(
        raw_session.exec(
            select(ResourceRecord)
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(
                col(ResourceRecord.project_id) == project_id,
                col(Resource.key) == resource_key,
                col(Plugin.slug) == "communications",
            )
            .order_by(col(ResourceRecord.id).asc())
        ).all()
    )


def _surface_profile_ref(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    provider_key: str,
    profile_ref: str | None,
    credential_ref: str | None,
) -> str:
    """Resolve the one profile that physically owns a provider surface."""

    if profile_ref is not None:
        _validate_ref(profile_ref, "profile_ref")
    normalized = _normalize_profile_ref(profile_ref) if profile_ref else None
    candidates: list[tuple[str, dict[str, Any]]] = []
    for row in _resource_records(
        session,
        project_id=project_id,
        resource_key="communication-profile",
    ):
        data = dict(row.data_json or {})
        candidate_ref = str(data.get("profile_ref") or row.external_id or "").strip()
        if not candidate_ref or (normalized is not None and candidate_ref != normalized):
            continue
        facets = data.get("provider_facets")
        facet = facets.get(provider_key) if isinstance(facets, dict) else None
        local_surface = provider_key == "local-agent-chat" and not credential_ref
        if not isinstance(facet, dict) and not local_surface:
            continue
        facet = facet if isinstance(facet, dict) else {}
        bound_credential_ref = str(facet.get("credential_ref") or "").strip() if facet else ""
        if credential_ref and bound_credential_ref != credential_ref.strip():
            continue
        candidates.append((candidate_ref, facet))

    if normalized is not None:
        if not candidates:
            raise ValidationError(
                "profile_ref must name a communication profile bound to provider_key",
                data={
                    "profile_ref": normalized,
                    "provider_key": provider_key,
                    "next_action": "Select a profile with a matching provider facet.",
                },
            )
        return normalized
    if len(candidates) == 1:
        return candidates[0][0]
    if not candidates:
        raise ValidationError(
            "profile_ref is required because no communication profile owns provider_key",
            data={
                "provider_key": provider_key,
                "next_action": "Create or select a communication profile with this provider facet.",
            },
        )
    raise ValidationError(
        "profile_ref is required because provider_key has multiple communication profiles",
        data={
            "provider_key": provider_key,
            "candidate_profile_refs": [candidate[0] for candidate in candidates],
            "next_action": "Pass profile_ref to bind this surface to one profile.",
        },
    )


def _communication_profile_out(
    session: Session | ExecutionContext,
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationProfileOut:
    key = str(data.get("key") or "")
    enabled = bool(data.get("enabled", True))
    provider_facets = {
        str(k): dict(v)
        for k, v in dict(data.get("provider_facets") or {}).items()
        if isinstance(v, dict)
    }
    binding_status, binding_issues = communication_profile_binding_summary(
        session,
        project_id=project_id,
        provider_facets=provider_facets,
        enabled=enabled,
    )
    return CommunicationProfileOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        profile_ref=str(data.get("profile_ref") or _communication_profile_ref(key)),
        key=key,
        enabled=enabled,
        identity=dict(data.get("identity") or {}),
        agent_guidance=dict(data.get("agent_guidance") or {}),
        provider_facets=provider_facets,
        access_policy=dict(data.get("access_policy") or {}),
        visibility_policy=dict(data.get("visibility_policy") or {}),
        trigger_policy=dict(data.get("trigger_policy") or {}),
        context_policy=dict(data.get("context_policy") or {}),
        response_policy=dict(data.get("response_policy") or {}),
        send_policy=dict(data.get("send_policy") or {}),
        handoff_policy=dict(data.get("handoff_policy") or {}),
        approval_policy=dict(data.get("approval_policy") or {}),
        metadata_json=dict(data.get("metadata_json") or {}),
        binding_status=binding_status,
        binding_issues=binding_issues,
    )


def _communication_surface_out(
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationSurfaceOut:
    surface_ref = str(data.get("surface_ref") or data.get("channel_ref") or "")
    raw_binding_state = str(data.get("surface_binding_state") or "ready")
    binding_state: Literal["ready", "repair-required"] = (
        "repair-required" if raw_binding_state == "repair-required" else "ready"
    )
    binding_issue = data.get("surface_binding_issue")
    binding_issues = (
        [{"code": binding_issue}]
        if binding_state == "repair-required" and isinstance(binding_issue, str) and binding_issue
        else []
    )
    return CommunicationSurfaceOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        surface_ref=surface_ref,
        channel_ref=str(data.get("channel_ref") or surface_ref),
        provider_key=str(data.get("provider_key") or ""),
        profile_ref=str(data.get("profile_ref") or ""),
        kind=str(data.get("kind") or data.get("channel_type") or ""),
        display_name=(
            data.get("display_name") if isinstance(data.get("display_name"), str) else None
        ),
        credential_ref=(
            data.get("credential_ref") if isinstance(data.get("credential_ref"), str) else None
        ),
        safe_external_ref=(
            data.get("safe_external_ref")
            if isinstance(data.get("safe_external_ref"), str)
            else None
        ),
        ingest_enabled=bool(data.get("ingest_enabled", True)),
        send_enabled=bool(data.get("send_enabled", True)),
        capabilities=dict(data.get("capabilities") or {}),
        audience=str(data.get("audience") or "unknown"),
        intent=dict(data.get("intent") or {}),
        agent_guidance=dict(data.get("agent_guidance") or {}),
        data_scope=dict(data.get("data_scope") or {}),
        external_context=dict(data.get("external_context") or {}),
        metadata_json=dict(data.get("metadata_json") or data.get("metadata") or {}),
        binding_state=binding_state,
        binding_issues=binding_issues,
    )


def _communication_contact_out(
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationContactOut:
    key = str(data.get("key") or "")
    provider_refs: dict[str, list[str]] = {}
    for provider, refs in dict(data.get("provider_refs") or {}).items():
        provider_refs[str(provider)] = _string_list(refs)
    return CommunicationContactOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        contact_ref=str(data.get("contact_ref") or _communication_contact_ref(key)),
        key=key,
        display_name=str(data.get("display_name") or key),
        kind=str(data.get("kind") or "person"),
        status=str(data.get("status") or "unknown"),
        provider_refs=provider_refs,
        safe_external_refs=_string_list(data.get("safe_external_refs")),
        metadata_json=dict(data.get("metadata_json") or {}),
    )


def _communication_membership_out(
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationMembershipOut:
    surface_ref = str(data.get("surface_ref") or "")
    member_ref = str(data.get("member_ref") or "")
    return CommunicationMembershipOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        membership_ref=str(data.get("membership_ref") or _membership_ref(surface_ref, member_ref)),
        surface_ref=surface_ref,
        member_ref=member_ref,
        provider_key=str(data.get("provider_key") or ""),
        membership_kind=str(data.get("membership_kind") or "profile"),
        status=str(data.get("status") or "unknown"),
        roles=[str(item) for item in data.get("roles") or []],
        permissions=dict(data.get("permissions") or {}),
        scope_status=dict(data.get("scope_status") or {}),
        metadata_json=dict(data.get("metadata_json") or {}),
    )


def _communication_target_out(
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationTargetOut:
    key = str(data.get("key") or "")
    return CommunicationTargetOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        target_ref=str(data.get("target_ref") or _communication_target_ref(key)),
        key=key,
        display_name=(
            data.get("display_name") if isinstance(data.get("display_name"), str) else None
        ),
        provider_key=str(data.get("provider_key") or ""),
        surface_ref=str(data.get("surface_ref") or ""),
        profile_ref=data.get("profile_ref") if isinstance(data.get("profile_ref"), str) else None,
        thread_ref=data.get("thread_ref") if isinstance(data.get("thread_ref"), str) else None,
        enabled=bool(data.get("enabled", True)),
        action_ref=data.get("action_ref") if isinstance(data.get("action_ref"), str) else None,
        action_input_defaults=dict(data.get("action_input_defaults") or {}),
        send_policy=dict(data.get("send_policy") or {}),
        metadata_json=dict(data.get("metadata_json") or {}),
    )


def _communication_route_out(
    record_id: int | None,
    project_id: int,
    data: dict[str, Any],
) -> CommunicationRouteOut:
    key = str(data.get("key") or "")
    return CommunicationRouteOut(
        record_id=int(record_id or 0),
        project_id=project_id,
        route_ref=str(data.get("route_ref") or _communication_route_ref(key)),
        key=key,
        enabled=bool(data.get("enabled", True)),
        source_surface_refs=_string_list(data.get("source_surface_refs")),
        target_refs=_string_list(data.get("target_refs")),
        allowed_profile_refs=_string_list(data.get("allowed_profile_refs")),
        requires_approval=bool(data.get("requires_approval", False)),
        field_policy=dict(data.get("field_policy") or {}),
        metadata_json=dict(data.get("metadata_json") or {}),
    )


def _default_action_ref(provider_key: str) -> str | None:
    match provider_key.strip():
        case "telegram":
            return "communications.telegram.message.send"
        case "slack-bot":
            return "communications.slack-bot.message.send"
        case "smtp":
            return "communications.smtp.email.send"
        case "hubspot":
            return "gtm.hubspot.transactional.single_email.send"
        case "local-agent-chat":
            return "localAgentChat.createMessage"
        case _:
            return None


def _target_action_defaults(
    session: Session | ExecutionContext,
    target: CommunicationTargetOut,
) -> dict[str, Any]:
    defaults = dict(target.action_input_defaults or {})
    if target.provider_key == "slack-bot":
        defaults.setdefault("surface_ref", target.surface_ref)
        if target.profile_ref:
            defaults.setdefault("profile_ref", target.profile_ref)
        if target.thread_ref:
            defaults.setdefault("thread_ref", target.thread_ref)
    elif target.provider_key == "telegram":
        defaults["surface_ref"] = target.surface_ref
        if target.profile_ref:
            defaults["profile_ref"] = target.profile_ref
    elif target.provider_key == "hubspot":
        defaults.setdefault("contact_ref", target.surface_ref)
    return defaults


def _target_policy_profile_ref(
    target: CommunicationTargetOut,
    requested_profile_ref: str | None,
) -> str | None:
    if requested_profile_ref and requested_profile_ref.strip():
        return _normalize_profile_ref(requested_profile_ref)
    if target.profile_ref:
        return _normalize_profile_ref(target.profile_ref)
    policy = dict(target.send_policy or {})
    for key in ("default_actor_ref", "default_profile_ref"):
        value = policy.get(key) or target.metadata_json.get(key)
        if isinstance(value, str) and value.strip():
            return _normalize_profile_ref(value)
    allowed_profiles = _string_list(policy.get("allowed_profile_refs"))
    if len(allowed_profiles) == 1:
        return _normalize_profile_ref(allowed_profiles[0])
    return None


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _select_context_fields(data: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    return {field: data.get(field) for field in fields if field in _CONTEXT_ALLOWED_FIELDS}
