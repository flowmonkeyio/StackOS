"""Durable profile/session identity for the Playwright browser lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlmodel import Session, col, select

from stackos.browser.identity import BROWSER_PROVIDER, project_id_from_session_ref
from stackos.browser.runtime import NativeSessionState
from stackos.db.models import BrowserProfile, BrowserSession
from stackos.repositories.base import Envelope, NotFoundError, Page, ValidationError


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


def _required_id(value: int | None) -> int:
    if value is None:
        raise RuntimeError("expected persisted row id")
    return int(value)


class BrowserRuntimeStatusOut(BaseModel):
    provider: str
    package_installed: bool
    package_version: str | None
    browser_downloaded: bool
    browser_path_present: bool = False
    live_session_refs: list[str]
    repair: str | None = None


class BrowserProfileOut(BaseModel):
    """Public profile identity; legacy database columns are not active controls."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    profile_key: str
    name: str
    provider: str
    status: str
    profile_ref: str
    metadata_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class BrowserSessionOut(BaseModel):
    """Safe selected-session detail or bulk session summary."""

    id: int
    project_id: int
    profile_id: int
    profile_ref: str
    session_ref: str
    provider: str
    status: str
    healthy: bool | None = None
    repair: str | None = None
    cli_argv: list[str]
    native_cli: dict[str, Any] | None = None
    metadata_json: dict[str, Any] | None
    started_at: datetime
    ended_at: datetime | None
    updated_at: datetime


class BrowserRepository:
    """The single durable project/profile/session owner.

    BrowserActionReceipt and the historic Playwright-only columns remain in the
    database for retention, but this repository intentionally has no active
    receipt, artifact, page, URL, or launch-option writer.
    """

    def __init__(self, session: Session) -> None:
        self._s = session

    def require_project(self, project_id: int, *, reserve: bool = False) -> None:
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(self._s).require_available(project_id, reserve=reserve)

    def profile_ref(self, *, project_id: int, profile_key: str) -> str:
        return f"browser-profile:project-{project_id}:{profile_key}"

    def session_ref(self, *, project_id: int, profile_key: str, session_key: str) -> str:
        return f"browser-session:project-{project_id}:{profile_key}:{session_key}"

    @staticmethod
    def project_id_from_session_ref(session_ref: str) -> int:
        try:
            return project_id_from_session_ref(session_ref)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def create_profile(
        self,
        *,
        project_id: int,
        profile_key: str,
        name: str | None,
        metadata_json: dict[str, Any] | None,
    ) -> Envelope[BrowserProfileOut]:
        self.require_project(project_id, reserve=True)
        ref = self.profile_ref(project_id=project_id, profile_key=profile_key)
        row = self._s.exec(
            select(BrowserProfile).where(
                col(BrowserProfile.project_id) == project_id,
                col(BrowserProfile.profile_key) == profile_key,
            )
        ).first()
        now = _utcnow()
        if row is None:
            row = BrowserProfile(
                project_id=project_id,
                profile_key=profile_key,
                name=name or profile_key,
                provider=BROWSER_PROVIDER,
                profile_ref=ref,
                metadata_json=metadata_json,
            )
        else:
            row.name = name or row.name
            row.provider = BROWSER_PROVIDER
            row.status = "ready"
            row.profile_ref = ref
            if metadata_json is not None:
                row.metadata_json = metadata_json
            row.updated_at = now
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(data=BrowserProfileOut.model_validate(row), project_id=project_id)

    def list_profiles(self, *, project_id: int) -> Page[BrowserProfileOut]:
        self.require_project(project_id)
        rows = list(
            self._s.exec(
                select(BrowserProfile)
                .where(col(BrowserProfile.project_id) == project_id)
                .order_by(col(BrowserProfile.id).asc())
            ).all()
        )
        # Profile identity and storage survive the driver change. Report the active
        # provider even before first session reconciliation persists the new value.
        return Page(
            items=[
                BrowserProfileOut.model_validate(row).model_copy(
                    update={"provider": BROWSER_PROVIDER}
                )
                for row in rows
            ],
            total_estimate=len(rows),
        )

    def get_profile(self, *, project_id: int, profile_ref: str) -> BrowserProfile:
        row = self._s.exec(
            select(BrowserProfile).where(
                col(BrowserProfile.project_id) == project_id,
                col(BrowserProfile.profile_ref) == profile_ref,
            )
        ).first()
        if row is None:
            raise NotFoundError(
                "browser profile not found",
                data={"project_id": project_id, "profile_ref": profile_ref},
            )
        return row

    def create_or_update_session(
        self,
        *,
        project_id: int,
        profile: BrowserProfile,
        session_ref: str,
        metadata_json: dict[str, Any] | None,
        status: Literal["running", "starting"] = "running",
    ) -> Envelope[BrowserSessionOut]:
        self.require_project(project_id, reserve=True)
        row = self._s.exec(
            select(BrowserSession).where(
                col(BrowserSession.project_id) == project_id,
                col(BrowserSession.session_ref) == session_ref,
            )
        ).first()
        now = _utcnow()
        profile.provider = BROWSER_PROVIDER
        if row is None:
            row = BrowserSession(
                project_id=project_id,
                profile_id=_required_id(profile.id),
                session_ref=session_ref,
                provider=BROWSER_PROVIDER,
                status=status,
                headless=False,
                metadata_json=metadata_json,
            )
        else:
            row.profile_id = _required_id(profile.id)
            row.provider = BROWSER_PROVIDER
            if status == "starting" or row.status not in {"starting", "running"}:
                row.started_at = now
            row.status = status
            row.headless = False
            if metadata_json is not None:
                row.metadata_json = metadata_json
            row.ended_at = None
            row.updated_at = now
        self._s.add(profile)
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(data=self._session_out(row, profile), project_id=project_id)

    def session_rows(self, *, project_id: int) -> list[tuple[BrowserSession, BrowserProfile]]:
        """Take one ordered inventory for native inspection and reconciliation."""
        self.require_project(project_id)
        return list(
            self._s.exec(
                select(BrowserSession, BrowserProfile)
                .join(BrowserProfile, col(BrowserSession.profile_id) == col(BrowserProfile.id))
                .where(
                    col(BrowserSession.project_id) == project_id,
                    col(BrowserProfile.project_id) == project_id,
                )
                .order_by(col(BrowserSession.id).asc())
            ).all()
        )

    def reconcile_sessions(
        self,
        *,
        project_id: int,
        observed: list[tuple[BrowserSession, BrowserProfile, NativeSessionState]],
        include_native_cli: bool = False,
    ) -> list[BrowserSessionOut]:
        """Reconcile only the rows inspected, then commit once for the batch."""
        # Native probes may yield to cleanup. Recheck the project after the await.
        self.require_project(project_id)
        for row, profile, state in observed:
            if (
                row.project_id != project_id
                or profile.project_id != project_id
                or row.profile_id != profile.id
                or state.session_ref != row.session_ref
                or state.profile_ref != profile.profile_ref
            ):
                raise ValidationError("Browser observation does not match the selected session")

        changed = False
        now = _utcnow()
        for row, profile, state in observed:
            next_status = row.status
            ended_at: datetime | object | None = row.ended_at
            if state.owned:
                next_status = state.status
                ended_at = None
            elif state.status == "stopped":
                next_status = "stopped"
                ended_at = row.ended_at or now
            elif row.status in {"starting", "running", "failed"}:
                next_status = "stale"
                ended_at = now
            if (
                row.status != next_status
                or row.ended_at != ended_at
                or row.provider != BROWSER_PROVIDER
                or profile.provider != BROWSER_PROVIDER
            ):
                profile.provider = row.provider = BROWSER_PROVIDER
                row.status = next_status
                row.ended_at = ended_at if isinstance(ended_at, datetime) else None
                row.updated_at = now
                self._s.add(row)
                changed = True
        # Commit expires ORM rows. Build the response first to avoid reloading
        # every session and profile when even one worker has changed state.
        results = [
            self._session_out(row, profile, state=state, include_native_cli=include_native_cli)
            for row, profile, state in observed
        ]
        if changed:
            self._s.commit()
        return results

    def get_session(
        self, *, project_id: int, session_ref: str
    ) -> tuple[BrowserSession, BrowserProfile]:
        row = self._s.exec(
            select(BrowserSession, BrowserProfile)
            .join(BrowserProfile, col(BrowserSession.profile_id) == col(BrowserProfile.id))
            .where(
                col(BrowserSession.project_id) == project_id,
                col(BrowserProfile.project_id) == project_id,
                col(BrowserSession.session_ref) == session_ref,
            )
        ).first()
        if row is None:
            raise NotFoundError(
                "browser session not found",
                data={"project_id": project_id, "session_ref": session_ref},
            )
        return row

    def session_out(
        self,
        session_row: BrowserSession,
        profile: BrowserProfile | None = None,
        *,
        state: NativeSessionState | None = None,
        include_native_cli: bool = False,
    ) -> BrowserSessionOut:
        if profile is None:
            profile = self._s.get(BrowserProfile, session_row.profile_id)
            if profile is None:
                raise NotFoundError(
                    "browser profile not found", data={"profile_id": session_row.profile_id}
                )
        return self._session_out(
            session_row,
            profile,
            state=state,
            include_native_cli=include_native_cli,
        )

    @staticmethod
    def _session_out(
        session_row: BrowserSession,
        profile: BrowserProfile,
        *,
        state: NativeSessionState | None = None,
        include_native_cli: bool = False,
    ) -> BrowserSessionOut:
        selected_native_cli: dict[str, Any] | None = None
        healthy: bool | None = None
        repair: str | None = None
        if state is not None:
            healthy = state.healthy if state.owned else None
            repair = state.repair
            if include_native_cli and state.healthy and state.owned and state.instance_id:
                selected_native_cli = {"instance_id": state.instance_id}
        return BrowserSessionOut(
            id=_required_id(session_row.id),
            project_id=session_row.project_id,
            profile_id=session_row.profile_id,
            profile_ref=profile.profile_ref,
            session_ref=session_row.session_ref,
            provider=session_row.provider,
            status=session_row.status,
            healthy=healthy,
            repair=repair,
            cli_argv=["stackos.browser", "--session", session_row.session_ref],
            native_cli=selected_native_cli,
            metadata_json=session_row.metadata_json,
            started_at=session_row.started_at,
            ended_at=session_row.ended_at,
            updated_at=session_row.updated_at,
        )


__all__ = [
    "BrowserProfileOut",
    "BrowserRepository",
    "BrowserRuntimeStatusOut",
    "BrowserSessionOut",
]
