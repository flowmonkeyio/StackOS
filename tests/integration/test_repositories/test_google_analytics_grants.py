"""GA grant persistence and stale-write fencing with disposable Accounts."""

import asyncio
import json
import logging
import time

import httpx
import pytest
from sqlmodel import Session, select

from stackos.actions import ActionRepository
from stackos.auth_providers import AuthRepository
from stackos.db.models import Credential, CredentialScope, CredentialUsageEvent
from stackos.mcp.tools.plugins import ProviderDescribeInput
from stackos.operations.auth_handlers import AccountTestInput
from stackos.repositories.base import ConflictError

TOKEN = "ga-account-grants-secret-canary"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
TOKENINFO = f"https://oauth2.googleapis.com/tokeninfo?access_token={TOKEN}"
SUMMARIES = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries?pageSize=1"
METADATA = "https://analyticsdata.googleapis.com/v1beta/properties/1234/metadata"

pytestmark = pytest.mark.asyncio


def _store(repo, project_id):
    return repo.store_credential(
        provider_key="google-analytics",
        auth_method_key="oauth2_access_token",
        display_name="Grant regression Account",
        fields={"access_token": TOKEN},
        attach_project_id=project_id,
    ).data.credential_ref


def _evidence(scope=SCOPE):
    return {"scope": scope, "expires_in": "3600", "exp": str(int(time.time()) + 3600)}


def _probe_response(httpx_mock, scope=SCOPE, token=TOKEN):
    httpx_mock.add_response(
        url=f"https://oauth2.googleapis.com/tokeninfo?access_token={token}", json=_evidence(scope)
    )
    httpx_mock.add_response(url=SUMMARIES, json={"accountSummaries": []})


def _state(session, ref):
    session.expire_all()
    credential = session.exec(select(Credential).where(Credential.credential_ref == ref)).one()
    scopes = session.exec(
        select(CredentialScope).where(CredentialScope.credential_id == credential.id)
    ).all()
    return credential, sorted(row.scope for row in scopes)


async def _action(session, project_id, ref):
    return await ActionRepository(session).execute(
        project_id=project_id,
        action_ref="seo.ga4.properties.metadata.get",
        credential_ref=ref,
        input_json={"property_ref": "1234"},
    )


@pytest.mark.parametrize("scope,allowed", [(SCOPE, True), ("openid", False)])
async def test_provider_grants_control_existing_ga_action(
    session, project_id, httpx_mock, scope, allowed, caplog
):
    caplog.set_level(logging.INFO, logger="httpx")
    repo = AuthRepository(session)
    ref = _store(repo, project_id)
    described = ActionRepository(session).describe(
        project_id=project_id, action_ref="seo.ga4.properties.metadata.get"
    )
    assert not described.availability.executable
    assert described.exposure.next_action.tool == "account.test"
    assert described.exposure.next_action.arguments["credential_ref"] == ref
    AccountTestInput.model_validate(described.exposure.next_action.arguments)
    with pytest.raises(ConflictError, match="scopes"):
        await _action(session, project_id, ref)
    assert httpx_mock.get_requests() == []
    _probe_response(httpx_mock, scope)
    out = (await repo.test(project_id=project_id, credential_ref=ref)).data
    assert out.ok
    credential, scopes = _state(session, ref)
    assert credential.config_json["scope_status"] == "known"
    assert scopes == [scope]
    described = ActionRepository(session).describe(
        project_id=project_id, action_ref="seo.ga4.properties.metadata.get"
    )
    assert described.availability.executable is allowed
    if not allowed:
        assert described.availability.reasons == ["credential_scopes_missing"]
        assert described.exposure.next_action.tool == "provider.describe"
        ProviderDescribeInput.model_validate(described.exposure.next_action.arguments)
    if allowed:
        httpx_mock.add_response(url=METADATA, json={"name": "properties/1234/metadata"})
        await _action(session, project_id, ref)
        assert httpx_mock.get_requests()[-1].url == METADATA
    else:
        with pytest.raises(ConflictError, match="missing required scopes"):
            await _action(session, project_id, ref)
        assert len(httpx_mock.get_requests()) == 2
    events = session.exec(select(CredentialUsageEvent)).all()
    safe_output = json.dumps([e.model_dump(mode="json") for e in events])
    safe_output += out.model_dump_json() + repo.get_account(credential_ref=ref).model_dump_json()
    assert TOKEN not in safe_output + caplog.text


@pytest.mark.parametrize(
    "failure", ["denied", "missing", "malformed", "expired", "resource_denied"]
)
async def test_failed_reverification_clears_prior_grants(session, project_id, httpx_mock, failure):
    repo = AuthRepository(session)
    ref = _store(repo, project_id)
    _probe_response(httpx_mock)
    assert (await repo.test(project_id=project_id, credential_ref=ref)).data.ok
    assert _state(session, ref)[1] == [SCOPE]
    body = _evidence()
    if failure == "missing":
        del body["scope"]
    elif failure == "malformed":
        body["scope"] = [SCOPE]
    elif failure == "expired":
        body["exp"] = "1"
    httpx_mock.add_response(
        url=TOKENINFO, status_code=400 if failure == "denied" else 200, json=body
    )
    if failure == "resource_denied":
        httpx_mock.add_response(url=SUMMARIES, status_code=403, json={"error": {"message": TOKEN}})
    out = (await repo.test(project_id=project_id, credential_ref=ref)).data
    assert not out.ok
    credential, scopes = _state(session, ref)
    assert scopes == []
    assert credential.config_json["scope_status"] == "unknown"
    before = len(httpx_mock.get_requests())
    with pytest.raises(ConflictError, match="scopes"):
        await _action(session, project_id, ref)
    assert len(httpx_mock.get_requests()) == before
    events = session.exec(select(CredentialUsageEvent)).all()
    assert TOKEN not in out.model_dump_json() + json.dumps(
        [e.model_dump(mode="json") for e in events]
    )


@pytest.mark.parametrize("change", ["replace", "revoke", "detach", "reattach", "concurrent"])
async def test_stale_probe_cannot_restore_grants(session, project_id, httpx_mock, change):
    repo = AuthRepository(session)
    ref = _store(repo, project_id)
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(request):
        entered.set()
        await release.wait()
        return httpx.Response(200, json=_evidence())

    httpx_mock.add_callback(held, url=TOKENINFO)
    httpx_mock.add_response(url=SUMMARIES, json={"accountSummaries": []}, is_reusable=True)
    old = asyncio.create_task(repo.test(project_id=project_id, credential_ref=ref))
    await asyncio.wait_for(entered.wait(), 5)
    with Session(session.get_bind()) as changes:
        newer = AuthRepository(changes)
        if change == "replace":
            newer.update_credential(
                credential_ref=ref, fields={"access_token": "replacement-canary"}, display_name=None
            )
            httpx_mock.add_response(
                url="https://oauth2.googleapis.com/tokeninfo?access_token=replacement-canary",
                json=_evidence("openid"),
            )
            assert (await newer.test(project_id=project_id, credential_ref=ref)).data.ok
        elif change in {"revoke", "detach", "reattach"}:
            newer.detach_account(project_id=project_id, credential_ref=ref)
            if change == "revoke":
                newer.revoke(credential_ref=ref)
            elif change == "reattach":
                newer.attach_account(project_id=project_id, credential_ref=ref)
        else:
            httpx_mock.add_response(url=TOKENINFO, json=_evidence("openid"))
            assert (await newer.test(project_id=project_id, credential_ref=ref)).data.ok
    credential, scopes = _state(session, ref)
    before = (credential.model_dump(), scopes)
    usage_count = len(session.exec(select(CredentialUsageEvent)).all())
    release.set()
    with pytest.raises(ConflictError, match="changed during"):
        await old
    credential, scopes = _state(session, ref)
    assert (credential.model_dump(), scopes) == before
    assert len(session.exec(select(CredentialUsageEvent)).all()) == usage_count
    assert scopes == (["openid"] if change in {"replace", "concurrent"} else [])
