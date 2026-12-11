"""Daemon-internal credential resolution, renewal, and scope enforcement."""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any, ClassVar, Literal

import httpx
from sqlmodel import col, select
from stackos_connectors import ConnectorAuth
from stackos_connectors import auth as connector_auth
from stackos_connectors.auth import OAuthProviderContract, OAuthTokenError

from stackos.db.models import (
    Credential,
    CredentialScope,
    IntegrationCredential,
    ProjectCredential,
)
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.projects import IntegrationCredentialRepository

from .oauth import OAuthTokenRequestError
from .schema import ResolvedCredential
from .utils import utcnow

_RENEWAL_WINDOW = timedelta(seconds=60)
_MAX_OAUTH_REFRESH_LOCKS = 1024


def _get_oauth_refresh_lock(credential_id: int) -> asyncio.Lock:
    """Return the per-loop OAuth refresh lock, evicting idle entries above the cap."""
    loop = asyncio.get_running_loop()
    locks = CredentialResolutionMixin._oauth_refresh_locks
    lock_key = (id(loop), credential_id)
    if lock_key not in locks and len(locks) >= _MAX_OAUTH_REFRESH_LOCKS:
        stale_keys = [
            existing_key
            for existing_key, existing_lock in list(locks.items())
            if not existing_lock.locked()
        ]
        for stale_key in stale_keys:
            locks.pop(stale_key, None)
            if len(locks) < _MAX_OAUTH_REFRESH_LOCKS:
                break
    return locks.setdefault(lock_key, asyncio.Lock())


class CredentialResolutionMixin:
    """Resolve opaque references and keep renewable credentials usable."""

    _oauth_refresh_locks: ClassVar[dict[tuple[int, int], asyncio.Lock]] = {}

    def require_attached_account(
        self,
        *,
        project_id: int,
        credential_ref: str,
        provider_key: str | None = None,
        require_connected: bool = True,
    ) -> Credential:
        """Validate one Account through the sole project-attachment boundary."""
        self._require_project(project_id)
        credential = self._s.exec(
            select(Credential).where(col(Credential.credential_ref) == credential_ref)
        ).first()
        from .access import require_account_owner

        try:
            credential = require_account_owner(self._s, credential)
        except NotFoundError:
            # Preserve attachment callers' repair context without exposing
            # whether the supplied ref exists for another owner/environment.
            raise NotFoundError(
                "Account not found",
                data={
                    "project_id": project_id,
                    "credential_ref": credential_ref,
                    "provider_key": provider_key,
                    "next_action": "Select an existing Account or create one in Accounts setup.",
                },
            ) from None
        assert credential.id is not None
        attachment = self._s.exec(
            select(ProjectCredential).where(
                col(ProjectCredential.project_id) == project_id,
                col(ProjectCredential.credential_id) == credential.id,
            )
        ).first()
        if attachment is None:
            raise NotFoundError(
                f"Account {credential_ref!r} is not attached to project {project_id}",
                data={
                    "project_id": project_id,
                    "credential_ref": credential_ref,
                },
            )
        if credential.revoked_at is not None or credential.integration_credential_id is None:
            raise ConflictError(
                "Account is revoked",
                data={"credential_ref": credential_ref},
            )
        if provider_key is not None and credential.provider_key != provider_key:
            raise ValidationError(
                "Account provider does not match the requested provider",
                data={
                    "credential_ref": credential_ref,
                    "credential_provider": credential.provider_key,
                    "provider_key": provider_key,
                },
            )
        if require_connected and credential.status != "connected":
            raise ConflictError(
                "Account is not connected",
                data={
                    "credential_ref": credential_ref,
                    "status": credential.status,
                },
            )
        if require_connected and credential.provider_key == "cfobooth":
            # Check before action idempotency can return a stored response.
            from stackos.integrations.cfobooth import account_key_identity

            try:
                account_key_identity(self._s, credential.id)
            except ValidationError as exc:
                raise ConflictError(
                    exc.detail,
                    data={"credential_ref": credential_ref, "status": "repair-required"},
                ) from None
        return credential

    async def resolve_for_execution(
        self,
        *,
        project_id: int,
        provider_key: str | None,
        credential_ref: str | None,
        operation: str,
        required_scopes: list[str] | tuple[str, ...] | None = None,
    ) -> ResolvedCredential:
        """Resolve, renew if needed, then enforce declared action scopes."""
        return await self._resolve_for_use(
            project_id=project_id,
            provider_key=provider_key,
            credential_ref=credential_ref,
            operation=operation,
            required_scopes=required_scopes,
        )

    async def _resolve_for_use(
        self,
        *,
        project_id: int | None,
        provider_key: str | None,
        credential_ref: str | None,
        operation: str,
        required_scopes: list[str] | tuple[str, ...] | None = None,
        local_admin: bool = False,
        allow_unverified: bool = False,
    ) -> ResolvedCredential:

        credential, row = self._resolve_credential(
            project_id=project_id,
            credential_ref=credential_ref,
            local_admin=local_admin,
        )
        if provider_key is not None and credential.provider_key != provider_key:
            raise ValidationError(
                "credential provider does not match action provider",
                data={
                    "credential_ref": credential.credential_ref,
                    "credential_provider": credential.provider_key,
                    "action_provider": provider_key,
                },
            )
        if credential.status not in {"connected", "expired"} and not (
            allow_unverified
            and credential.provider_key == "cfobooth"
            and credential.status in {"pending", "repair-required"}
        ):
            raise ConflictError(
                "credential is not connected",
                data={
                    "credential_ref": credential.credential_ref,
                    "status": credential.status,
                },
            )
        if credential.provider_key == "google-search-console" and required_scopes:
            # Search Console's explicit write opt-in is an Account policy ceiling,
            # even when Google retains a broader grant. The package owns the
            # selected scopes and their compatibility. Other providers may use
            # optional grants beyond their base contract, so retain their policy.
            selected_contract = self._get_oauth_contract(credential)
            outside_selection = sorted(
                scope
                for scope in set(required_scopes)
                if not connector_auth.scope_satisfies(
                    credential.provider_key, scope, set(selected_contract.scopes)
                )
            )
            if outside_selection:
                raise ConflictError(
                    "credential is missing required scopes in its selected access mode",
                    data={
                        "credential_ref": credential.credential_ref,
                        "missing_scopes": outside_selection,
                        "next_action": (
                            "Edit this Account's access selection and acquire the required "
                            "grant before retrying."
                        ),
                    },
                )
        contract = self._optional_oauth_contract(credential)
        if contract is not None and self._needs_renewal(
            credential=credential,
            row=row,
            contract=contract,
        ):
            credential, row = await self._renew_under_lock(
                project_id=project_id,
                credential_ref=credential.credential_ref,
                contract=contract,
                local_admin=local_admin,
            )
        elif credential.expires_at is not None and credential.expires_at <= utcnow():
            credential.status = "repair-required"
            credential.updated_at = utcnow()
            self._s.add(credential)
            self._s.commit()
            raise ConflictError(
                "credential has expired and cannot be renewed",
                data={
                    "credential_ref": credential.credential_ref,
                    "status": "repair-required",
                    "next_action": "Reconnect this provider credential.",
                },
            )
        if self._uses_scoped_auth(credential):
            self._require_scopes(
                credential=credential,
                required_scopes=tuple(required_scopes or ()),
            )
        assert row.id is not None
        secret_payload = IntegrationCredentialRepository(self._target).get_decrypted(row.id)
        self.record_usage_event(
            credential=credential,
            provider_key=credential.provider_key,
            operation=operation,
            status="used",
            metadata_json={
                "credential_ref": credential.credential_ref,
                "required_scope_count": len(required_scopes or ()),
            },
            project_id=project_id,
        )
        self._s.commit()
        return ResolvedCredential(
            credential=credential,
            integration=row,
            secret_payload=secret_payload,
            config_json=credential.config_json,
        )

    async def _renew_under_lock(
        self,
        *,
        project_id: int | None,
        credential_ref: str,
        contract: OAuthProviderContract,
        local_admin: bool = False,
    ) -> tuple[Credential, IntegrationCredential]:
        credential, row = self._resolve_credential(
            project_id=project_id,
            credential_ref=credential_ref,
            local_admin=local_admin,
        )
        assert row.id is not None
        lock = _get_oauth_refresh_lock(row.id)
        async with lock:
            self._s.expire_all()
            credential, row = self._resolve_credential(
                project_id=project_id,
                credential_ref=credential_ref,
                local_admin=local_admin,
            )
            # The saved identity may have changed while this acquisition waited.
            current_contract = self._optional_oauth_contract(credential)
            if current_contract is None or credential.status not in {"connected", "expired"}:
                raise ConflictError("credential changed before renewal")
            contract = current_contract
            if not self._needs_renewal(
                credential=credential,
                row=row,
                contract=contract,
            ):
                return credential, row
            payload = self._json_payload(row)
            expected_updated_at = row.updated_at
            try:
                grant_type: Literal["client_credentials", "jwt_bearer", "refresh_token"] = (
                    "client_credentials"
                    if contract.flow == "client_credentials"
                    else "jwt_bearer"
                    if contract.flow == "jwt_bearer"
                    else "refresh_token"
                )
                try:
                    token_result = await connector_auth.request_token(
                        credential.provider_key,
                        auth=ConnectorAuth(
                            credential.auth_method_key,
                            payload,
                            credential.config_json or {},
                        ),
                        grant_type=grant_type,
                        refresh_token=payload.get("refresh_token")
                        if grant_type == "refresh_token"
                        else None,
                    )
                except OAuthTokenError as exc:
                    if exc.category == "invalid_input":
                        raise ValidationError(str(exc)) from None
                    raise OAuthTokenRequestError(
                        str(exc),
                        provider_key=credential.provider_key,
                        retryable=exc.retryable,
                        repair_required=exc.repair_required,
                        status_code=exc.status_code,
                    ) from None
            except OAuthTokenRequestError as exc:
                if not exc.repair_required:
                    self._record_retryable_renewal_failure(
                        credential=credential,
                        provider_key=credential.provider_key,
                        reason="token-endpoint-unavailable",
                    )
                    raise ConflictError(
                        "credential renewal is temporarily unavailable",
                        data={
                            "credential_ref": credential_ref,
                            "status": "temporarily-unavailable",
                            "next_action": "Retry credential resolution later.",
                        },
                        retryable=exc.retryable,
                    ) from None
                self._mark_renewal_failed(
                    row=row,
                    credential=credential,
                    payload=payload,
                    expected_updated_at=expected_updated_at,
                )
                raise ConflictError(
                    "credential renewal failed",
                    data={
                        "credential_ref": credential_ref,
                        "status": "repair-required",
                        "next_action": "Reconnect this provider credential.",
                    },
                ) from None
            except httpx.HTTPError:
                self._record_retryable_renewal_failure(
                    credential=credential,
                    provider_key=credential.provider_key,
                    reason="token-endpoint-network-failure",
                )
                raise ConflictError(
                    "credential renewal is temporarily unavailable",
                    data={
                        "credential_ref": credential_ref,
                        "status": "temporarily-unavailable",
                        "next_action": "Retry credential resolution later.",
                    },
                    retryable=True,
                ) from None
            except (ValueError, ValidationError):
                self._mark_renewal_failed(
                    row=row,
                    credential=credential,
                    payload=payload,
                    expected_updated_at=expected_updated_at,
                )
                raise ConflictError(
                    "credential renewal failed",
                    data={
                        "credential_ref": credential_ref,
                        "status": "repair-required",
                        "next_action": "Reconnect this provider credential.",
                    },
                ) from None
            updated_payload = dict(payload)
            updated_payload["access_token"] = token_result.access_token
            refresh_value = token_result.refresh_token
            if isinstance(refresh_value, str) and refresh_value.strip():
                updated_payload["refresh_token"] = refresh_value.strip()
            expires_at = None
            raw_expires_in = token_result.expires_in
            if isinstance(raw_expires_in, (int, float)) and raw_expires_in > 0:
                expires_at = utcnow() + timedelta(seconds=float(raw_expires_in))
            safe_config = dict(credential.config_json or {})
            safe_config["oauth_connection_status"] = "connected"
            response_declares_scopes = token_result.scopes is not None
            if response_declares_scopes or contract.flow in {"client_credentials", "jwt_bearer"}:
                safe_config["scope_status"] = "known"
            if contract.flow == "jwt_bearer":
                safe_config["scope_evidence_source"] = "google_service_account_exchange"
                safe_config["scope_request_scopes"] = list(contract.scopes)
                safe_config["scope_evidence_basis"] = (
                    "provider_response"
                    if token_result.scopes_present
                    else "accepted_signed_request"
                )
            safe_config.update(token_result.config_updates)
            if not self._cas_profile_update(
                row=row,
                credential=credential,
                expected_updated_at=expected_updated_at,
                payload=updated_payload,
                safe_config=safe_config,
                expires_at=expires_at,
            ):
                self._s.expire_all()
                current_credential, current_row = self._resolve_credential(
                    project_id=project_id,
                    credential_ref=credential_ref,
                    local_admin=local_admin,
                )
                current_contract = self._optional_oauth_contract(current_credential)
                if current_contract is not None and not self._needs_renewal(
                    credential=current_credential,
                    row=current_row,
                    contract=current_contract,
                ):
                    return current_credential, current_row
                raise ConflictError(
                    "credential changed during renewal",
                    data={
                        "credential_ref": credential_ref,
                        "status": "retryable-conflict",
                        "next_action": "Retry credential resolution.",
                    },
                )
            credential.status = "connected"
            credential.expires_at = expires_at
            credential.config_json = self._safe_config(safe_config)
            credential.updated_at = utcnow()
            self._s.add(credential)
            self._replace_scopes(
                credential=credential,
                token_result=token_result,
                fallback_scopes=(
                    contract.scopes
                    if contract.flow in {"client_credentials", "jwt_bearer"}
                    else None
                ),
                contract=contract,
            )
            self.record_refresh_event(
                credential=credential,
                provider_key=credential.provider_key,
                status="refreshed",
                metadata_json={"flow": contract.flow},
                project_id=project_id,
            )
            self._s.commit()
            self._s.expire_all()
            return self._resolve_credential(
                project_id=project_id,
                credential_ref=credential_ref,
                local_admin=local_admin,
            )

    def _mark_renewal_failed(
        self,
        *,
        row: IntegrationCredential,
        credential: Credential,
        payload: dict[str, Any],
        expected_updated_at: Any,
    ) -> None:
        safe_config = dict(credential.config_json or {})
        safe_config["oauth_connection_status"] = "repair-required"
        if not self._cas_profile_update(
            row=row,
            credential=credential,
            expected_updated_at=expected_updated_at,
            payload=payload,
            safe_config=safe_config,
            expires_at=credential.expires_at,
        ):
            return
        credential.status = "repair-required"
        credential.config_json = self._safe_config(safe_config)
        credential.updated_at = utcnow()
        self._s.add(credential)
        self.record_refresh_event(
            credential=credential,
            provider_key=credential.provider_key,
            status="failed",
            metadata_json={"reason": "provider-renewal-failed"},
        )
        self._s.commit()

    def _record_retryable_renewal_failure(
        self,
        *,
        credential: Credential,
        provider_key: str,
        reason: str,
    ) -> None:
        self.record_refresh_event(
            credential=credential,
            provider_key=provider_key,
            status="retryable-failure",
            metadata_json={"reason": reason},
        )
        self._s.commit()

    def _require_scopes(
        self,
        *,
        credential: Credential,
        required_scopes: tuple[str, ...],
        granted_scopes: set[str] | None = None,
    ) -> None:
        normalized_required = tuple(sorted({scope.strip() for scope in required_scopes if scope}))
        if not normalized_required:
            return
        scope_status = (credential.config_json or {}).get("scope_status")
        if scope_status != "known":
            raise ConflictError(
                "credential scopes are unknown",
                data={
                    "reason_code": "credential_scopes_unknown",
                    "credential_ref": credential.credential_ref,
                    "required_scopes": list(normalized_required),
                    "next_action": "Reconnect this credential to record provider grants.",
                },
            )
        assert credential.id is not None
        granted = (
            granted_scopes
            if granted_scopes is not None
            else {
                row.scope
                for row in self._s.exec(
                    select(CredentialScope).where(
                        col(CredentialScope.credential_id) == credential.id
                    )
                ).all()
            }
        )
        missing = sorted(
            scope
            for scope in normalized_required
            if not connector_auth.scope_satisfies(credential.provider_key, scope, granted)
        )
        if missing:
            raise ConflictError(
                "credential is missing required scopes",
                data={
                    "reason_code": "credential_scopes_missing",
                    "credential_ref": credential.credential_ref,
                    "missing_scopes": missing,
                    "next_action": "Reconnect this credential with the required grants.",
                },
            )

    def _optional_oauth_contract(
        self,
        credential: Credential,
    ) -> OAuthProviderContract | None:
        method = self._configured_auth_method(credential)
        if credential.auth_method_key == "service-account":
            if method is None:
                raise ValidationError(
                    "saved service-account method is unavailable",
                    data={
                        "provider_key": credential.provider_key,
                        "credential_ref": credential.credential_ref,
                        "next_action": "Restore the provider method or select a supported Account.",
                    },
                )
            return self._get_oauth_contract(credential)
        has_refresh_material = bool(
            method is not None and any(field.key == "refresh_token" for field in method.fields)
        )
        if method is not None and not (
            method.interactive
            or method.auth_type == "oauth-client-credentials"
            or has_refresh_material
        ):
            return None
        try:
            return self._get_oauth_contract(credential)
        except ValidationError:
            return None

    def _uses_scoped_auth(self, credential: Credential) -> bool:
        method = self._configured_auth_method(credential)
        return self._method_requires_local_scope_gate(method)

    def _configured_auth_method(self, credential: Credential) -> Any | None:
        method_key = credential.auth_method_key
        if not method_key:
            return None
        provider = self._get_provider(
            credential.provider_key,
            required=False,
            sync=False,
        )
        if provider is None:
            return None
        return self._get_auth_method(provider, method_key, required=False)

    def _needs_renewal(
        self,
        *,
        credential: Credential,
        row: IntegrationCredential,
        contract: OAuthProviderContract,
    ) -> bool:
        payload = self._json_payload(row)
        if contract.flow in {"client_credentials", "jwt_bearer"} and not payload.get(
            "access_token"
        ):
            return True
        if contract.flow == "jwt_bearer" and credential.expires_at is None:
            return True
        if contract.flow == "jwt_bearer":
            requested = (credential.config_json or {}).get("scope_request_scopes")
            if isinstance(requested, list):
                if set(requested) != set(contract.scopes):
                    return True
            else:
                # Older releases did not retain requested scopes. Reacquire
                # once if the cached grant cannot serve the saved selection.
                granted = {
                    scope.scope
                    for scope in self._s.exec(
                        select(CredentialScope).where(
                            col(CredentialScope.credential_id) == credential.id
                        )
                    ).all()
                }
                if any(
                    not connector_auth.scope_satisfies(credential.provider_key, scope, granted)
                    for scope in contract.scopes
                ):
                    return True
        if (
            contract.flow == "authorization_code"
            and not payload.get("access_token")
            and payload.get("refresh_token")
        ):
            return True
        if credential.expires_at is None:
            return False
        return credential.expires_at <= utcnow() + _RENEWAL_WINDOW

    def _json_payload(self, row: IntegrationCredential) -> dict[str, Any]:
        assert row.id is not None
        try:
            payload = json.loads(
                IntegrationCredentialRepository(self._target).get_decrypted(row.id).decode("utf-8")
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConflictError("OAuth credential payload is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ConflictError("OAuth credential payload must be an object")
        return payload

    def _resolve_credential(
        self,
        *,
        project_id: int | None,
        credential_ref: str | None,
        local_admin: bool = False,
    ) -> tuple[Credential, IntegrationCredential]:
        if credential_ref is None:
            raise ValidationError("credential_ref is required")
        if project_id is None:
            if not local_admin:
                raise ValidationError("project_id is required for credential execution")
            return self._global_credential(credential_ref)
        credential = self.require_attached_account(
            project_id=project_id,
            credential_ref=credential_ref,
            require_connected=False,
        )
        row = self._s.get(IntegrationCredential, credential.integration_credential_id)
        if row is None:
            raise NotFoundError(
                "backing credential not found",
                data={"credential_ref": credential.credential_ref},
            )
        return credential, row
