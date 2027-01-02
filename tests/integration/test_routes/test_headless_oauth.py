"""Verify tracker authentication at the daemon boundary with a simulated provider."""

import json
from datetime import timedelta
from urllib.parse import parse_qs

import pytest
from sqlmodel import select

from stackos.auth_providers.repository.utils import utcnow
from stackos.db.models import Credential, CredentialAccount, CredentialScope
from stackos.headless.runner import repository_contract
from stackos.headless.tracker import Tracker, TrackerError
from stackos.repositories.projects import IntegrationCredentialRepository
from stackos.workflows.template_schema import ActionContractSpec
from tests.helpers.headless_world import World
from tests.integration.account_test_support import seed_test_account


@pytest.mark.parametrize("status", ["connected", "expired", "disconnected", "paused", "ambiguous"])
def test_tracker_daemon_refreshes_only_unambiguous_renewable_oauth(
    api, settings, tmp_path, monkeypatch, httpx_mock, status
):
    world = World(api, settings, tmp_path, monkeypatch)
    original = {
        "client_id": "fixture-client-id",
        "client_secret": "fixture-client-secret",
        "access_token": "expired-fixture-access",
        "refresh_token": "original-fixture-refresh",
    }
    with world.session() as session:
        stored = seed_test_account(
            session,
            project_id=world.project_id,
            provider_key="linear",
            secret_payload=json.dumps(original).encode(),
            config_json={"auth_method_key": "oauth2_authorization_code", "scope_status": "known"},
            expires_at=utcnow() - timedelta(minutes=5),
            status="expired" if status == "ambiguous" else status,
        )
        credential = session.exec(
            select(Credential).where(Credential.integration_credential_id == stored.data.id)
        ).one()
        assert credential.id is not None
        session.add(CredentialAccount(credential_id=credential.id, provider_account_id="org-1"))
        for scope in ("read", "write"):
            session.add(CredentialScope(credential_id=credential.id, scope=scope))
        session.commit()
        if status == "ambiguous":
            seed_test_account(
                session,
                project_id=world.project_id,
                provider_key="linear",
                display_name="Secondary",
                secret_payload=json.dumps(original).encode(),
                config_json={"auth_method_key": "oauth2_authorization_code"},
                expires_at=utcnow() - timedelta(minutes=5),
                status="expired",
            )

    rotated = {"access_token": "renewed-fixture-access", "refresh_token": "new-fixture-refresh"}
    operations = []

    def call(name, arguments):
        answer = world.call(name, arguments)
        operations.append(name)
        wire = json.dumps([arguments, answer])
        assert all(value not in wire for value in [*original.values(), *rotated.values()])
        return answer

    contracts = [ActionContractSpec.model_validate(item) for item in repository_contract().actions]
    tracker = Tracker(world.project_id, contracts, call)
    if status not in {"connected", "expired"}:
        with pytest.raises(TrackerError, match="not ready"):
            tracker.verify({})
        assert "account.test" not in operations
        assert not httpx_mock.get_requests()
        return

    httpx_mock.add_response(
        method="POST",
        url="https://api.linear.app/oauth/token",
        json={**rotated, "expires_in": 86400, "scope": "read write", "token_type": "Bearer"},
    )
    viewer = {"id": "user-1", "name": "Operator", "organization": {"id": "org-1", "name": "Sample"}}
    expected = ["toolProfile.resolve"]
    if status == "expired":
        expected.extend(["connection.list", "account.test", "toolProfile.resolve"])
        httpx_mock.add_response(
            method="POST", url="https://api.linear.app/graphql", json={"data": {"viewer": viewer}}
        )
    for _ in range(2):
        httpx_mock.add_response(
            method="POST", url="https://api.linear.app/graphql", json={"data": {"viewer": viewer}}
        )
        assert tracker.verify({}).startswith("signed in as ")

    assert operations == [*expected, "action.run", "action.run"]
    refresh, *reads = httpx_mock.get_requests()
    assert len(reads) == (3 if status == "expired" else 2)
    form = parse_qs(refresh.content.decode())
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == [original["refresh_token"]]
    for request in reads:
        assert request.headers["Authorization"] == f"Bearer {rotated['access_token']}"
    with world.session() as session:
        saved = json.loads(IntegrationCredentialRepository(session).get_decrypted(stored.data.id))
        assert rotated.items() <= saved.items()
