"""Account ownership shared by inventory, lifecycle and encrypted backing access."""

from typing import Any

from sqlmodel import Session, col

from stackos.db.model_auth import Credential
from stackos.execution_context import ExecutionContext
from stackos.repositories.base import NotFoundError
from stackos.repositories.project_access import system_environment_id, user_principal

# Existing operations only; native Telegram authorization remains local-only.
ACCOUNT_OPERATIONS = frozenset(
    {
        "account.list",
        "account.create",
        "account.get",
        "account.update",
        "account.start",
        "account.test",
        "account.revoke",
        "connection.list",
        "connection.attach",
        "connection.detach",
    }
)
ACCOUNT_SETUP_OPERATIONS = frozenset(
    {
        "account.create",
        "account.get",
        "account.update",
        "account.start",
        "account.revoke",
        "connection.attach",
        "connection.detach",
    }
)


def account_owner_values(session_or_ctx: Session | ExecutionContext) -> dict[str, str]:
    principal = user_principal(session_or_ctx)
    if principal is None:
        return {}
    return {"owner_user_id": principal.user_id, "environment_id": principal.environment_id}


def account_owner_filter(session_or_ctx: Session | ExecutionContext) -> Any:
    principal = user_principal(session_or_ctx)
    if principal is not None:
        return (col(Credential.owner_user_id) == principal.user_id) & (
            col(Credential.environment_id) == principal.environment_id
        )
    sys_env = system_environment_id(session_or_ctx)
    if sys_env is not None:
        return col(Credential.environment_id) == sys_env
    return True


def require_account_owner(
    session_or_ctx: Session | ExecutionContext,
    credential: Credential | None,
) -> Credential:
    principal = user_principal(session_or_ctx)
    sys_env = system_environment_id(session_or_ctx)
    if (
        credential is None
        or (
            principal is not None
            and (
                credential.owner_user_id != principal.user_id
                or credential.environment_id != principal.environment_id
            )
        )
        or (sys_env is not None and credential.environment_id != sys_env)
    ):
        raise NotFoundError("Account not found")
    return credential
