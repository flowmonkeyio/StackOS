"""Repository owning persisted server ``UserSession`` records."""

from __future__ import annotations

import time
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from stackos.db.model_auth import UserSession
from stackos.execution_context import ExecutionContext
from stackos.repositories.base import BaseRepository
from stackos.repositories.project_access import server_environment_id


class UserSessionRepository(BaseRepository):
    """Persist, lock, rotate, and revoke server-mode user session rows."""

    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        super().__init__(session_or_ctx)

    def get_by_digest(self, token_digest: str) -> UserSession | None:
        env_id = server_environment_id(self._target)
        query = select(UserSession).where(col(UserSession.token_digest) == token_digest)
        if env_id is not None:
            query = query.where(col(UserSession.environment_id) == env_id)
        return self._s.exec(query).first()

    def lock_by_digest(
        self,
        token_digest: str,
        *,
        environment_id: str | None = None,
        server_origin: str | None = None,
    ) -> list[UserSession]:
        scoped_env = (
            environment_id if environment_id is not None else server_environment_id(self._target)
        )
        query = select(UserSession).where(col(UserSession.token_digest) == token_digest)
        if scoped_env is not None:
            query = query.where(col(UserSession.environment_id) == scoped_env)
        if server_origin is not None:
            query = query.where(col(UserSession.server_origin) == server_origin)
        return self.lock_rows(query)

    def lock_for_user(
        self,
        *,
        user_id: str,
        environment_id: str,
    ) -> list[UserSession]:
        query = select(UserSession).where(
            col(UserSession.user_id) == user_id,
            col(UserSession.environment_id) == environment_id,
        )
        return self.lock_rows(query)

    def lock_rows(self, query: Any) -> list[UserSession]:
        """Acquire non-blocking row locks so async callers never stall on provider awaits."""
        try:
            return list(
                self._s.exec(
                    query.with_for_update(nowait=True).execution_options(populate_existing=True)
                ).all()
            )
        except OperationalError as exc:
            self._s.rollback()
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                raise HTTPException(409, {"code": "session_busy", "retryable": True}) from exc
            raise

    def create(
        self,
        *,
        token_digest: str,
        environment_id: str,
        server_origin: str,
        user_id: str,
        csrf_digest: str,
        encrypted_payload: bytes,
        nonce: bytes,
        expires_at: int,
        recovery: bool = False,
        replace_digest: str | None = None,
    ) -> UserSession:
        if replace_digest:
            for previous in self.lock_by_digest(
                replace_digest,
                environment_id=environment_id,
                server_origin=server_origin,
            ):
                self._s.delete(previous)
        row = UserSession(
            token_digest=token_digest,
            environment_id=environment_id,
            server_origin=server_origin,
            user_id=user_id,
            csrf_digest=csrf_digest,
            encrypted_payload=encrypted_payload,
            nonce=nonce,
            expires_at=expires_at,
            recovery=recovery,
        )
        self._s.add(row)
        self._s.commit()
        return row

    def update_tokens(
        self,
        row: UserSession,
        *,
        encrypted_payload: bytes,
        nonce: bytes,
    ) -> UserSession:
        row.encrypted_payload = encrypted_payload
        row.nonce = nonce
        self._s.add(row)
        self._s.commit()
        return row

    def delete_by_digest(self, token_digest: str) -> bool:
        row = self.get_by_digest(token_digest)
        if row is None:
            return False
        self._s.delete(row)
        self._s.commit()
        return True

    def delete_row(self, row: UserSession) -> None:
        self._s.delete(row)
        self._s.commit()

    def delete_for_user(self, *, user_id: str, environment_id: str) -> int:
        result = self._s.exec(
            delete(UserSession).where(
                col(UserSession.user_id) == user_id,
                col(UserSession.environment_id) == environment_id,
            )
        )
        self._s.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    def delete_expired(self, *, now: float | None = None) -> int:
        cutoff = int(time.time() if now is None else now)
        env_id = server_environment_id(self._target)
        stmt = delete(UserSession).where(col(UserSession.expires_at) <= cutoff)
        if env_id is not None:
            stmt = stmt.where(col(UserSession.environment_id) == env_id)
        result = self._s.exec(stmt)
        self._s.commit()
        return int(getattr(result, "rowcount", 0) or 0)


__all__ = ["UserSessionRepository"]
