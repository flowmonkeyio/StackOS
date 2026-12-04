"""Saved permission evidence must agree across discovery and execution."""

from copy import deepcopy

import pytest
from sqlalchemy import event
from sqlmodel import select

from stackos.action_availability import build_action_availability, build_action_availability_context
from stackos.actions import ActionRepository
from stackos.auth_providers import AuthRepository
from stackos.db.models import AuthProvider, Credential, CredentialScope, CredentialUsageEvent
from stackos.repositories.base import ConflictError

ACTION = "seo.ga4.properties.metadata.get"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"


def _account(session, project_id, name="Scope availability fixture"):
    ref = (
        AuthRepository(session)
        .store_credential(
            provider_key="google-analytics",
            auth_method_key="oauth2_access_token",
            display_name=name,
            fields={"access_token": "scope-availability-fixture"},
            attach_project_id=project_id,
        )
        .data.credential_ref
    )
    return session.exec(select(Credential).where(Credential.credential_ref == ref)).one()


@pytest.mark.parametrize(
    "method_key,auth_type,posture,requires_scopes,ready",
    [
        ("oauth2_access_token", "bearer", ("provider_probe", "local_required"), True, False),
        ("oauth2_access_token", "bearer", ("unavailable", "local_required"), True, False),
        ("oauth2_access_token", "bearer", ("unavailable", "provider_enforced"), True, True),
        ("oauth2_access_token", "oauth", None, True, False),
        ("oauth2_access_token", "oauth-client-credentials", None, True, False),
        ("oauth2_access_token", "bearer", None, True, True),
        ("service-account", "bearer", ("unavailable", "provider_enforced"), True, False),
        ("oauth2_access_token", "bearer", ("provider_probe", "local_required"), False, True),
        ("removed-method", "bearer", None, True, False),
    ],
)
def test_availability_uses_execution_method_policy(
    session, project_id, method_key, auth_type, posture, requires_scopes, ready
):
    credential = _account(session, project_id)
    manifest = ActionRepository(session).describe(project_id=project_id, action_ref=ACTION).manifest
    provider = session.exec(
        select(AuthProvider).where(AuthProvider.key == "google-analytics")
    ).one()
    config = deepcopy(provider.config_json)
    method = next(m for m in config["auth_methods"] if m["key"] == "oauth2_access_token")
    method["key"] = method_key if method_key != "removed-method" else "oauth2_access_token"
    method["auth_type"] = auth_type
    method["permission_verification"] = (
        {"evidence_source": posture[0], "enforcement": posture[1]} if posture else None
    )
    provider.config_json = config
    credential.auth_method_key = method_key
    session.add(provider)
    session.add(credential)
    session.commit()
    required = (SCOPE,) if requires_scopes else ()
    auth = AuthRepository(session)
    if auth._uses_scoped_auth(credential) and required:
        with pytest.raises(ConflictError, match="scopes are unknown"):
            auth._require_scopes(credential=credential, required_scopes=required)
    availability = build_action_availability(
        session,
        project_id=project_id,
        manifest=manifest.model_copy(update={"required_scopes": list(required)}),
        connector_keys={manifest.connector_key},
    )
    assert availability.executable is ready


@pytest.mark.parametrize("denied_scope_status", ["unknown", "known"])
def test_scope_eligibility_is_attached_existential_read_only_and_batched(
    session, project_id, monkeypatch, denied_scope_status
):
    denied = _account(session, project_id)
    eligible = _account(session, project_id, "Eligible Account")
    denied.config_json = {**denied.config_json, "scope_status": denied_scope_status}
    session.add(denied)
    eligible.config_json = {**eligible.config_json, "scope_status": "known"}
    session.add(eligible)
    session.add(CredentialScope(credential_id=eligible.id, scope=SCOPE))
    session.commit()
    manifest = ActionRepository(session).describe(project_id=project_id, action_ref=ACTION).manifest
    before = [row.model_dump() for row in session.exec(select(Credential)).all()]
    events_before = session.exec(select(CredentialUsageEvent)).all()
    statements = []

    def record(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    def no_execution(*_args, **_kwargs):
        pytest.fail("readiness must not resolve/decrypt/renew credentials")

    monkeypatch.setattr(AuthRepository, "resolve_for_execution", no_execution)
    event.listen(session.get_bind(), "before_cursor_execute", record)
    try:
        context = build_action_availability_context(session, project_id=project_id)
        availability = None
        for _ in range(100):
            availability = build_action_availability(
                session,
                project_id=project_id,
                manifest=manifest,
                connector_keys={manifest.connector_key},
                context=context,
            )
        assert availability.executable
        assert availability.credential_refs == [eligible.credential_ref]
        assert sum("credential_scopes" in sql for sql in statements) == 1
        assert sum("auth_providers" in sql for sql in statements) == 2
        assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
        assert not any("integration_credentials" in sql for sql in statements)
    finally:
        event.remove(session.get_bind(), "before_cursor_execute", record)
    assert [row.model_dump() for row in session.exec(select(Credential)).all()] == before
    assert session.exec(select(CredentialUsageEvent)).all() == events_before
    with pytest.raises(ConflictError, match="scopes"):
        AuthRepository(session)._require_scopes(credential=denied, required_scopes=(SCOPE,))
    AuthRepository(session).detach_account(
        project_id=project_id, credential_ref=eligible.credential_ref
    )
    unavailable = ActionRepository(session).describe(project_id=project_id, action_ref=ACTION)
    assert not unavailable.availability.executable
    assert unavailable.availability.credential_refs == [denied.credential_ref]


def test_readiness_preserves_provider_scope_implication(session, project_id):
    auth = AuthRepository(session)
    ref = auth.store_credential(
        provider_key="google-search-console",
        auth_method_key="oauth2_access_token",
        display_name="Search Console grant fixture",
        fields={"access_token": "fixture"},
        attach_project_id=project_id,
    ).data.credential_ref
    credential = session.exec(select(Credential).where(Credential.credential_ref == ref)).one()
    # Stored evidence fixture: OAuth methods enforce local scopes. Secret material
    # is deliberately not used by either read-only assessment below.
    credential.auth_method_key = "oauth2_authorization_code"
    credential.config_json = {**credential.config_json, "scope_status": "known"}
    session.add(credential)
    session.add(
        CredentialScope(
            credential_id=credential.id, scope="https://www.googleapis.com/auth/webmasters"
        )
    )
    session.commit()
    assert auth._uses_scoped_auth(credential)
    auth._require_scopes(
        credential=credential,
        required_scopes=("https://www.googleapis.com/auth/webmasters.readonly",),
    )
    described = ActionRepository(session).describe(
        project_id=project_id, action_ref="seo.search-console.sites.list"
    )
    assert described.availability.executable
    assert described.availability.credential_refs == [ref]
