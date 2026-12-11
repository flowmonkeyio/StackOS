"""Repositories for StackOS projects, credentials, budgets, and schedules."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator
from pydantic import ValidationError as SchemaValidationError
from sqlalchemy import and_, func, or_, text, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from stackos.db.models import (
    AgentRequest,
    Credential,
    IntegrationBudget,
    IntegrationCredential,
    Project,
    Run,
    RunPlan,
    ScheduledJob,
    TrackerItemStatus,
    WorkspaceBinding,
)
from stackos.operations.tracker.schemas import TaskMcpConfigRef
from stackos.repositories.base import (
    BaseRepository,
    BudgetExceededError,
    ConflictError,
    Envelope,
    NotFoundError,
    Page,
    ValidationError,
    _normalise_limit,
    cursor_paginate_desc,
)
from stackos.repositories.tracker.schema import (
    ActiveExecutionOut,
    AgentStatsMetricsOut,
    WorkDurationOut,
)


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_project_name = TypeAdapter(ProjectName)


def validate_project_name(value: Any) -> str:
    try:
        return _project_name.validate_python(value)
    except SchemaValidationError as exc:
        raise ValidationError(
            "project name must be a nonblank string of at most 200 characters"
        ) from exc


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    order_index: int
    domain: str
    niche: str | None
    locale: str
    is_active: bool
    cleanup_json: dict[str, Any] | None = None
    schedule_json: dict[str, Any] | None
    primary_workspace_binding_id: int | None = None
    project_dir: str | None = None
    project_folder_status: (
        Literal["ready", "directoryless", "missing", "unavailable", "conflict"] | None
    ) = None
    project_folder_issue: str | None = None
    created_at: datetime
    updated_at: datetime


class PortfolioTaskOut(BaseModel):
    id: int
    key: str
    title: str
    status: str
    updated_at: datetime


class ProjectPortfolioItemOut(BaseModel):
    id: int
    slug: str
    name: str
    domain: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime | None = None
    latest_task: PortfolioTaskOut | None
    ticket_count: int
    ticket_counts: dict[str, int]


class IntegrationCredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime


class IntegrationBudgetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    kind: str
    monthly_budget_usd: float
    alert_threshold_pct: int
    current_month_spend: float
    current_month_calls: int
    qps: float
    last_reset: datetime
    created_at: datetime
    updated_at: datetime


class ScheduleExecution(BaseModel):
    """Native launch settings; project_dir only fences a saved legacy target."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_dir: str | None = Field(default=None, min_length=1)
    connection_id: str | None = Field(default=None, min_length=36, max_length=36)
    host_key: str | None = Field(default=None, min_length=1)
    mcp_config_ref: TaskMcpConfigRef | None = None

    @model_validator(mode="after")
    def execution_target(self) -> ScheduleExecution:
        if self.project_dir is not None and self.connection_id is not None:
            raise ValueError("select a local directory or connected computer, not both")
        if self.connection_id is not None and self.mcp_config_ref is not None:
            raise ValueError("connected computer MCP configuration stays local")
        return self


class ScheduleConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: str = Field(min_length=1, max_length=120)
    cron_expr: str = Field(min_length=1, max_length=120)
    enabled: bool = False
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, min_length=1, max_length=100)
    template_key: str | None = Field(default=None, min_length=1, max_length=160)
    goal: str | None = Field(default=None, min_length=1)
    inputs_json: dict[str, Any] | None = None
    execution_json: ScheduleExecution | None = None


class ScheduledJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    kind: str
    cron_expr: str
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_status: str | None
    enabled: bool
    name: str | None
    timezone: str | None
    template_key: str | None
    goal: str | None
    inputs_json: dict[str, Any] | None
    execution_json: ScheduleExecution | None
    last_request_id: int | None
    setup_issue: str | None = None


class ScheduleRemovalOut(BaseModel):
    project_id: int
    job_id: int
    removed: bool = True


class ScheduledNativeExecutionOut(BaseModel):
    invocation_id: str
    agent: str
    host_key: str
    model: str | None = None
    started_at: str
    thread_id: str | None = None
    request_id: int
    live_usage: dict[str, Any] | None = None


class ScheduledRunOut(BaseModel):
    project_id: int
    request_id: int
    schedule_id: int
    schedule_name: str
    template_key: str | None
    workflow_title: str | None
    run_plan_id: int | None
    run_id: int | None
    task_key: str | None
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: float | None
    work_duration: WorkDurationOut | None = None
    agent_stats: AgentStatsMetricsOut | None
    active_execution: ScheduledNativeExecutionOut | ActiveExecutionOut | None
    request_status: str
    native_execution: ScheduledNativeExecutionOut | None = None
    outcome_status: str | None = None
    summary: str | None = None
    error: str | None = None
    usage: dict[str, Any] | None = None


class ProjectRepository(BaseRepository):
    """CRUD for the project container."""

    def require_available(self, project_id: int, *, reserve: bool = False) -> Project:
        """Fence admissions against cleanup using the existing SQLite write transaction.

        Writers reserve immediately before persisting admission, without an await
        or commit between this check and that write. Reads use a fresh SELECT so
        an old Session identity map cannot authorize work after cleanup starts.
        """
        from .project_access import require_project

        require_project(self._target, project_id)
        if reserve:
            self._s.exec(update(Project).where(col(Project.id) == project_id).values(id=Project.id))
        row = self._s.exec(
            select(Project)
            .where(Project.id == project_id)
            .execution_options(populate_existing=True)
        ).first()
        if row is None:
            raise NotFoundError(f"project {project_id} not found", data={"project_id": project_id})
        if row.cleanup_json is not None:
            raise ConflictError(
                "project cleanup is incomplete; retry the confirmed deletion",
                data={"project_id": project_id, "cleanup": row.cleanup_json},
            )
        return row

    def create(
        self,
        *,
        slug: str,
        name: str,
        domain: str,
        niche: str | None = None,
        locale: str = "en-US",
        schedule_json: dict[str, Any] | None = None,
    ) -> Envelope[ProjectOut]:
        from stackos.mcp.errors import ToolNotGrantedError

        from .project_access import project_owner_filter, server_environment_id, user_principal

        principal = user_principal(self._target)
        if server_environment_id(self._target) is not None and principal is None:
            raise ToolNotGrantedError("verified environment principal required")
        name = validate_project_name(name)
        self._lock_order()
        now = _utcnow()
        owner_scope = project_owner_filter(self._target)
        if (
            self._s.exec(select(Project.id).where(Project.slug == slug, owner_scope)).first()
            is not None
        ):
            raise ConflictError(f"project slug {slug!r} already exists")
        next_order = (
            self._s.exec(select(func.max(Project.order_index)).where(owner_scope)).one() or 0
        ) + 1
        row = Project(
            owner_user_id=principal.user_id if principal is not None else None,
            environment_id=principal.environment_id if principal is not None else None,
            slug=slug,
            name=name,
            order_index=next_order,
            domain=domain,
            niche=niche,
            locale=locale,
            schedule_json=schedule_json,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self._s.add(row)
        try:
            self._s.commit()
        except IntegrityError as exc:
            self._s.rollback()
            raise ConflictError(f"project slug {slug!r} already exists") from exc
        self._s.refresh(row)
        return Envelope(data=self._out(row), project_id=row.id)

    def get(self, id_or_slug: int | str) -> ProjectOut:
        row = self._fetch_row(id_or_slug)
        return self._out(row)

    def _workspace_binding_index(
        self,
    ) -> tuple[dict[int, WorkspaceBinding], set[int], dict[Path, set[int]]]:
        from .project_access import user_principal

        if user_principal(self._target) is not None:
            return {}, set(), {}
        bindings = self._s.exec(select(WorkspaceBinding)).all()
        by_id: dict[int, WorkspaceBinding] = {}
        projects_with_dir: set[int] = set()
        resolved_cache: dict[str, Path | None] = {}
        owners_by_root: dict[Path, set[int]] = {}
        for binding in bindings:
            if binding.id is not None:
                by_id[binding.id] = binding
            raw = binding.last_known_root
            if not raw:
                continue
            projects_with_dir.add(binding.project_id)
            if raw not in resolved_cache:
                try:
                    resolved_cache[raw] = Path(raw).resolve()
                except (OSError, RuntimeError, ValueError):
                    resolved_cache[raw] = None
            resolved = resolved_cache[raw]
            if resolved is not None:
                owners_by_root.setdefault(resolved, set()).add(binding.project_id)
        return by_id, projects_with_dir, owners_by_root

    def _out(
        self,
        row: Project,
        *,
        _binding_index: tuple[dict[int, WorkspaceBinding], set[int], dict[Path, set[int]]]
        | None = None,
    ) -> ProjectOut:
        from .project_access import user_principal

        out = ProjectOut.model_validate(row)
        if user_principal(self._target) is not None:
            return out.model_copy(
                update={
                    "project_folder_status": "directoryless",
                    "project_folder_issue": (
                        "This project has no local folder. Local agent files are unavailable; "
                        "projects without a local folder can continue using other features."
                    ),
                }
            )
        setup = (
            "Ask your setup agent to select this project's folder once from its existing "
            "workspace bindings in project setup. "
            "Projects without a local folder can continue using other features."
        )
        binding = (
            (
                _binding_index[0].get(row.primary_workspace_binding_id)
                if _binding_index is not None
                else self._s.get(WorkspaceBinding, row.primary_workspace_binding_id)
            )
            if row.primary_workspace_binding_id
            else None
        )
        if row.primary_workspace_binding_id is None:
            if _binding_index is not None:
                has_directory = row.id in _binding_index[1]
            else:
                has_directory = (
                    self._s.exec(
                        select(WorkspaceBinding.id)
                        .where(
                            WorkspaceBinding.project_id == row.id,
                            col(WorkspaceBinding.last_known_root).is_not(None),
                            WorkspaceBinding.last_known_root != "",
                        )
                        .limit(1)
                    ).first()
                    is not None
                )
            return out.model_copy(
                update={
                    "project_folder_status": "missing" if has_directory else "directoryless",
                    "project_folder_issue": setup
                    if has_directory
                    else (
                        "This project has no local folder. Local agent files are unavailable; "
                        "projects without a local folder can continue using other features."
                    ),
                }
            )
        if binding is None:
            return out.model_copy(
                update={
                    "project_folder_status": "missing",
                    "project_folder_issue": setup,
                }
            )
        conflict = (
            "The configured folder is associated with another project. Repair the existing "
            "binding in project setup before loading local agents."
        )
        if binding.project_id != row.id:
            return out.model_copy(
                update={
                    "project_folder_status": "conflict",
                    "project_folder_issue": conflict,
                }
            )
        if not binding.last_known_root:
            return out.model_copy(
                update={"project_folder_status": "missing", "project_folder_issue": setup}
            )
        try:
            if not Path(binding.last_known_root).is_absolute():
                raise ValueError("unavailable folder")
            root = Path(binding.last_known_root).resolve(strict=True)
            if not root.is_dir() or not root.is_absolute() or root == Path(root.anchor):
                raise ValueError("unavailable folder")
            # Match the exact project/path association enforced by projectAgent.*.
            if _binding_index is not None:
                owners = _binding_index[2].get(root, set())
            else:
                owners = set()
                for candidate in self._s.exec(select(WorkspaceBinding)).all():
                    try:
                        if (
                            candidate.last_known_root
                            and Path(candidate.last_known_root).resolve() == root
                        ):
                            owners.add(candidate.project_id)
                    except (OSError, RuntimeError, ValueError):
                        continue
        except (OSError, RuntimeError, ValueError):
            return out.model_copy(
                update={
                    "project_folder_status": "unavailable",
                    "project_folder_issue": "The configured project folder is unavailable. "
                    "Reconnect that folder and retry, or ask your setup agent to repair "
                    "this project's existing binding.",
                }
            )
        if owners != {row.id}:
            return out.model_copy(
                update={
                    "project_folder_status": "conflict",
                    "project_folder_issue": conflict,
                }
            )
        return out.model_copy(update={"project_dir": str(root), "project_folder_status": "ready"})

    def resolve_identifier(
        self,
        *,
        project_id: int | None = None,
        project_slug: str | None = None,
        project_name: str | None = None,
    ) -> ProjectOut:
        """Resolve one project by an agent-discoverable identifier."""
        if project_id is not None:
            return self.get(project_id)
        if project_slug is not None:
            return self.get(project_slug)
        if project_name is None:
            raise ValidationError("one of project_id, project_slug, or project_name is required")
        from .project_access import project_owner_filter

        rows = self._s.exec(
            select(Project).where(Project.name == project_name, project_owner_filter(self._target))
        ).all()
        if len(rows) == 1:
            return self._out(rows[0])
        if len(rows) > 1:
            raise ValidationError(
                "project_name matches multiple projects; pass project_id or project_slug"
            )
        raise NotFoundError(f"project named {project_name!r} not found")

    def list_ids(
        self,
        *,
        active_only: bool = False,
        available_only: bool = False,
    ) -> list[int]:
        """Return project IDs visible to the current owner/environment scope."""
        from stackos.db.json_expressions import json_kind

        from .project_access import project_owner_filter

        stmt = select(Project.id).where(project_owner_filter(self._target))
        if active_only:
            stmt = stmt.where(col(Project.is_active).is_(True))
        if available_only:
            stmt = stmt.where(
                json_kind(col(Project.cleanup_json)).is_(None)
                | (json_kind(col(Project.cleanup_json)) == "null")
            )
        return [int(pid) for pid in self._s.exec(stmt.order_by(col(Project.id))).all() if pid]

    def has_any(self) -> bool:
        """Return whether any project exists within the current owner/environment scope."""
        from .project_access import project_owner_filter

        return (
            self._s.exec(
                select(Project.id).where(project_owner_filter(self._target)).limit(1)
            ).first()
            is not None
        )

    def list(
        self,
        *,
        active_only: bool = False,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[ProjectOut]:
        from .project_access import project_owner_filter

        stmt = select(Project).where(project_owner_filter(self._target))
        if active_only:
            stmt = stmt.where(col(Project.is_active).is_(True))
        size = _normalise_limit(limit)
        total = self._s.exec(select(func.count()).select_from(stmt.subquery())).one()
        if after_id is not None:
            anchor = self._s.exec(stmt.where(Project.id == after_id)).first()
            if anchor is None:
                raise ValidationError(
                    "project cursor no longer matches the list; refresh the first page"
                )
            stmt = stmt.where(
                or_(
                    col(Project.order_index) > anchor.order_index,
                    and_(
                        col(Project.order_index) == anchor.order_index, col(Project.id) > after_id
                    ),
                )
            )
        rows = self._s.exec(
            stmt.order_by(col(Project.order_index), col(Project.id)).limit(size + 1)
        ).all()
        page_rows = rows[:size]
        binding_index = self._workspace_binding_index() if page_rows else None
        items = [self._out(row, _binding_index=binding_index) for row in page_rows]
        return Page(
            items=items,
            next_cursor=items[-1].id if len(rows) > size else None,
            total_estimate=total,
        )

    def portfolio(
        self,
        *,
        project_id: int | None = None,
        is_active: bool | None = True,
        query: str | None = None,
        ticket_status: TrackerItemStatus | None = None,
        sort: Literal["recent", "name"] = "recent",
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[ProjectPortfolioItemOut]:
        from .project_portfolio import query_portfolio

        if project_id is not None:
            self._fetch_row(project_id)
        return query_portfolio(
            self._s,
            project_id=project_id,
            is_active=is_active,
            query=query,
            ticket_status=ticket_status,
            sort=sort,
            limit=limit,
            after_id=after_id,
        )

    def update(self, project_id: int, **patch: Any) -> Envelope[ProjectOut]:
        self.require_available(project_id, reserve=True)
        if "name" in patch:
            patch["name"] = validate_project_name(patch["name"])
        row = self._fetch_row(project_id)
        if "slug" in patch and patch["slug"] != row.slug:
            raise ValidationError("project slug is immutable")
        if "primary_workspace_binding_id" in patch:
            binding_id = patch["primary_workspace_binding_id"]
            if binding_id is not None:
                if type(binding_id) is not int or binding_id <= 0:
                    raise ValidationError(
                        "primary_workspace_binding_id must be a positive integer or null"
                    )
                binding = self._s.get(WorkspaceBinding, binding_id)
                if (
                    binding is None
                    or binding.project_id != project_id
                    or not binding.last_known_root
                ):
                    raise ValidationError(
                        "Select an existing directory workspace binding belonging to this project"
                    )
        allowed = {
            "name",
            "domain",
            "niche",
            "locale",
            "schedule_json",
            "is_active",
            "primary_workspace_binding_id",
        }
        if all(getattr(row, key) == value for key, value in patch.items() if key in allowed):
            return Envelope(data=self._out(row), project_id=row.id)
        for key, value in patch.items():
            if key in allowed:
                setattr(row, key, value)
        row.updated_at = _utcnow()
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(data=self._out(row), project_id=row.id)

    def move(
        self,
        project_id: int,
        *,
        placement: Literal["top", "before", "after"],
        anchor_id: int | None = None,
    ) -> Envelope[ProjectOut]:
        """Move one visible project, retaining every unseen/inactive catalog row."""
        if placement not in {"top", "before", "after"} or (
            (placement == "top") != (anchor_id is None)
        ):
            raise ValidationError("top requires no anchor; before/after require an anchor_id")
        self._lock_order()
        from .project_access import project_owner_filter

        rows = list(
            self._s.exec(
                select(Project)
                .where(project_owner_filter(self._target))
                .order_by(col(Project.order_index), col(Project.id))
            ).all()
        )
        target = next((row for row in rows if row.id == project_id and row.is_active), None)
        if target is None:
            raise NotFoundError("visible project not found")
        anchor = next((row for row in rows if row.id == anchor_id and row.is_active), None)
        if anchor_id is not None and anchor is None:
            raise NotFoundError("visible anchor project not found; refresh the project list")
        original = [row.id for row in rows]
        if anchor_id != project_id:
            rows.remove(target)
            position = 0 if anchor is None else rows.index(anchor) + (placement == "after")
            rows.insert(position, target)
        if original != [row.id for row in rows]:
            for position, row in enumerate(rows, start=1):
                if row.order_index != position:
                    row.order_index = position
                    self._s.add(row)
            self._s.commit()
        return Envelope(data=self._out(target), project_id=project_id)

    def _lock_order(self) -> None:
        # Serialize read/modify/write with moves and appends, including callers
        # whose dispatcher already owns a write transaction for idempotency.
        from .project_access import user_principal

        connection = self._s.connection()
        if connection.dialect.name == "postgresql":
            principal = user_principal(self._target)
            lock_key = (
                f"projects:order:{principal.environment_id}:{principal.user_id}"
                if principal is not None
                else "projects:order:standalone"
            )
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": lock_key},
            )
        else:
            driver = connection.connection.driver_connection
            assert driver is not None
            if not driver.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
        self._s.expire_all()

    def _fetch_row(self, id_or_slug: int | str) -> Project:
        from .project_access import project_owner_filter, require_project

        if isinstance(id_or_slug, int):
            row = self._s.get(Project, id_or_slug)
        else:
            row = self._s.exec(
                select(Project).where(
                    Project.slug == id_or_slug, project_owner_filter(self._target)
                )
            ).first()
        if row is None:
            raise NotFoundError("project or child not found")
        return require_project(self._target, row.id)


class IntegrationCredentialRepository(BaseRepository):
    """Encrypted backing storage for global Accounts."""

    def _require_server_owner(self, credential_id: int) -> None:
        from stackos.auth_providers.repository.access import require_account_owner

        from .project_access import server_environment_id

        if server_environment_id(self._target) is None:
            return
        account = self._s.exec(
            select(Credential).where(col(Credential.integration_credential_id) == credential_id)
        ).first()
        require_account_owner(self._target, account)

    def list(self) -> list[IntegrationCredentialOut]:
        from stackos.auth_providers.repository.access import account_owner_filter

        from .project_access import server_environment_id

        stmt = select(IntegrationCredential)
        if server_environment_id(self._target) is not None:
            owner_filter = account_owner_filter(self._target)
            stmt = stmt.join(
                Credential,
                col(Credential.integration_credential_id) == col(IntegrationCredential.id),
            ).where(owner_filter)
        rows = self._s.exec(stmt.order_by(col(IntegrationCredential.id).asc())).all()
        return [IntegrationCredentialOut.model_validate(row) for row in rows]

    def set(
        self,
        *,
        credential_ref: str,
        provider_key: str,
        secret_payload: bytes,
        integration_credential_id: int | None = None,
        commit: bool = True,
    ) -> Envelope[IntegrationCredentialOut]:
        from stackos.auth_providers.repository.access import (
            account_owner_filter,
            require_account_owner,
        )
        from stackos.crypto.aes_gcm import encrypt_account

        from .project_access import server_environment_id

        is_server = server_environment_id(self._target) is not None
        if is_server:
            # Fail closed on unauthenticated server sessions before reading/writing backing rows.
            account_owner_filter(self._target)

        account = self._s.exec(
            select(Credential).where(col(Credential.credential_ref) == credential_ref)
        ).first()
        if integration_credential_id is not None:
            if is_server:
                self._require_server_owner(integration_credential_id)
                require_account_owner(self._target, account)
            row = self._s.get(IntegrationCredential, integration_credential_id)
            if row is None:
                raise NotFoundError(f"credential backing {integration_credential_id} not found")
            if (
                account is None
                or account.integration_credential_id != integration_credential_id
                or account.provider_key != provider_key
            ):
                raise ValidationError(
                    "credential backing does not match the supplied Account identity"
                )
        else:
            if account is not None:
                raise ConflictError(
                    "Account already has encrypted credential backing",
                    data={"credential_ref": credential_ref},
                )
            row = None
        ciphertext, nonce = encrypt_account(
            secret_payload,
            credential_ref=credential_ref,
            provider_key=provider_key,
        )
        now = _utcnow()
        if row is None:
            row = IntegrationCredential(
                encrypted_payload=ciphertext,
                nonce=nonce,
                created_at=now,
                updated_at=now,
            )
        else:
            row.encrypted_payload = ciphertext
            row.nonce = nonce
            row.updated_at = now
        self._s.add(row)
        if commit:
            self._s.commit()
            self._s.refresh(row)
        else:
            self._s.flush()
        return Envelope(data=IntegrationCredentialOut.model_validate(row))

    def get_decrypted(self, credential_id: int) -> bytes:
        from stackos.auth_providers.repository.access import require_account_owner
        from stackos.crypto.aes_gcm import decrypt_account

        row = self._s.get(IntegrationCredential, credential_id)
        if row is None:
            raise NotFoundError(f"credential {credential_id} not found")
        account = self._s.exec(
            select(Credential).where(col(Credential.integration_credential_id) == credential_id)
        ).first()
        if account is None:
            raise NotFoundError(
                "Account identity for encrypted credential backing not found",
                data={"integration_credential_id": credential_id},
            )
        require_account_owner(self._target, account)
        return decrypt_account(
            row.encrypted_payload,
            nonce=row.nonce,
            credential_ref=account.credential_ref,
            provider_key=account.provider_key,
        )

    def mark_refreshed(self, credential_id: int) -> None:
        self._require_server_owner(credential_id)
        row = self._s.get(IntegrationCredential, credential_id)
        if row is None:
            raise NotFoundError(f"credential {credential_id} not found")
        row.updated_at = _utcnow()
        self._s.add(row)
        self._s.commit()

    def remove(
        self,
        credential_id: int,
        *,
        commit: bool = True,
    ) -> Envelope[IntegrationCredentialOut]:
        self._require_server_owner(credential_id)
        row = self._s.get(IntegrationCredential, credential_id)
        if row is None:
            raise NotFoundError(f"credential {credential_id} not found")
        out = IntegrationCredentialOut.model_validate(row)
        self._s.delete(row)
        if commit:
            self._s.commit()
        else:
            self._s.flush()
        return Envelope(data=out)

    def fetch_row(self, credential_id: int) -> IntegrationCredential:
        self._require_server_owner(credential_id)
        row = self._s.get(IntegrationCredential, credential_id)
        if row is None:
            raise NotFoundError(f"credential {credential_id} not found")
        return row


class IntegrationBudgetRepository(BaseRepository):
    """Project-scoped cost and rate budget rows for tool connectors."""

    def _require_tenant_project(self, project_id: int) -> None:
        from .project_access import (
            is_system_maintenance,
            require_project,
            server_environment_id,
            user_principal,
        )

        if (
            user_principal(self._target) is not None
            or is_system_maintenance(self._target)
            or server_environment_id(self._target) is not None
        ):
            require_project(self._target, project_id)

    def list(self, project_id: int) -> list[IntegrationBudgetOut]:
        self._require_tenant_project(project_id)
        rows = self._s.exec(
            select(IntegrationBudget)
            .where(col(IntegrationBudget.project_id) == project_id)
            .order_by(col(IntegrationBudget.kind).asc())
        ).all()
        return [IntegrationBudgetOut.model_validate(row) for row in rows]

    def get(self, project_id: int, kind: str) -> IntegrationBudgetOut:
        row = self._row(project_id, kind)
        return IntegrationBudgetOut.model_validate(row)

    def set(
        self,
        *,
        project_id: int,
        kind: str,
        monthly_budget_usd: float,
        alert_threshold_pct: int = 80,
        qps: float = 1.0,
    ) -> Envelope[IntegrationBudgetOut]:
        self._require_tenant_project(project_id)
        now = _utcnow()
        row = self._s.exec(
            select(IntegrationBudget).where(
                IntegrationBudget.project_id == project_id,
                IntegrationBudget.kind == kind,
            )
        ).first()
        if row is None:
            row = IntegrationBudget(
                project_id=project_id,
                kind=kind,
                monthly_budget_usd=monthly_budget_usd,
                alert_threshold_pct=alert_threshold_pct,
                current_month_spend=0.0,
                current_month_calls=0,
                qps=qps,
                last_reset=now,
                created_at=now,
                updated_at=now,
            )
        else:
            row.monthly_budget_usd = monthly_budget_usd
            row.alert_threshold_pct = alert_threshold_pct
            row.qps = qps
            row.updated_at = now
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(data=IntegrationBudgetOut.model_validate(row), project_id=project_id)

    def check_budget(
        self,
        *,
        project_id: int,
        kind: str,
        cost_usd: float = 0.0,
        now: datetime | None = None,
    ) -> IntegrationBudgetOut:
        """Read-only preflight verifying spend fits within the project's monthly budget."""
        ts = now or _utcnow()
        row = self._row(project_id, kind)
        current_spend = (
            0.0
            if (row.last_reset.year, row.last_reset.month) != (ts.year, ts.month)
            else row.current_month_spend
        )
        if current_spend + cost_usd > row.monthly_budget_usd:
            raise BudgetExceededError(
                "integration budget exceeded",
                data={
                    "project_id": project_id,
                    "kind": kind,
                    "monthly_budget_usd": row.monthly_budget_usd,
                    "current_month_spend": current_spend,
                    "attempted_cost_usd": cost_usd,
                },
            )
        return IntegrationBudgetOut.model_validate(row)

    def record_call(
        self,
        *,
        project_id: int,
        kind: str,
        cost_usd: float = 0.0,
        now: datetime | None = None,
    ) -> Envelope[IntegrationBudgetOut]:
        ts = now or _utcnow()
        row = self._row(project_id, kind)
        if (row.last_reset.year, row.last_reset.month) != (ts.year, ts.month):
            row.current_month_spend = 0.0
            row.current_month_calls = 0
            row.last_reset = ts
        if row.current_month_spend + cost_usd > row.monthly_budget_usd:
            raise BudgetExceededError(
                "integration budget exceeded",
                data={
                    "project_id": project_id,
                    "kind": kind,
                    "monthly_budget_usd": row.monthly_budget_usd,
                    "current_month_spend": row.current_month_spend,
                    "attempted_cost_usd": cost_usd,
                },
            )
        row.current_month_spend += cost_usd
        row.current_month_calls += 1
        row.updated_at = ts
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(data=IntegrationBudgetOut.model_validate(row), project_id=project_id)

    def _row(self, project_id: int, kind: str) -> IntegrationBudget:
        self._require_tenant_project(project_id)
        row = self._s.exec(
            select(IntegrationBudget).where(
                IntegrationBudget.project_id == project_id,
                IntegrationBudget.kind == kind,
            )
        ).first()
        if row is None:
            raise NotFoundError(
                f"budget not found for project={project_id} kind={kind!r}",
                data={"project_id": project_id, "kind": kind},
            )
        return row


class ScheduledJobRepository(BaseRepository):
    """Canonical project schedule configuration and linked execution projection."""

    def _require_tenant_project(self, project_id: int) -> None:
        from .project_access import (
            is_system_maintenance,
            require_project,
            server_environment_id,
            user_principal,
        )

        if (
            user_principal(self._target) is not None
            or is_system_maintenance(self._target)
            or server_environment_id(self._target) is not None
        ):
            require_project(self._target, project_id)

    def list(self, project_id: int) -> list[ScheduledJobOut]:
        self._require_tenant_project(project_id)
        rows = self._s.exec(
            select(ScheduledJob)
            .where(ScheduledJob.project_id == project_id)
            .order_by(ScheduledJob.id.asc())  # type: ignore[union-attr]
        ).all()
        return [self._out(row) for row in rows]

    def set(
        self,
        *,
        project_id: int,
        kind: str,
        cron_expr: str,
        enabled: bool = False,
        name: str | None = None,
        timezone: str | None = None,
        template_key: str | None = None,
        goal: str | None = None,
        inputs_json: dict[str, Any] | None = None,
        execution_json: dict[str, Any] | None = None,
    ) -> Envelope[ScheduledJobOut]:
        ProjectRepository(self._target).require_available(project_id, reserve=True)
        try:
            config = ScheduleConfiguration.model_validate(
                {
                    "kind": kind,
                    "cron_expr": cron_expr,
                    "enabled": enabled,
                    "name": name,
                    "timezone": timezone,
                    "template_key": template_key,
                    "goal": goal,
                    "inputs_json": inputs_json,
                    "execution_json": execution_json,
                }
            ).model_dump(mode="json")
            if execution_json is not None:
                # Retain only deliberately supplied native launch options.
                config["execution_json"] = ScheduleExecution.model_validate(
                    execution_json
                ).model_dump(mode="json", exclude_unset=True)
        except SchemaValidationError as exc:
            raise ValidationError(
                "Invalid schedule configuration",
                data={
                    "errors": exc.errors(include_input=False, include_url=False),
                },
            ) from None
        self.validate_configuration(project_id, config)
        row = self._s.exec(
            select(ScheduledJob).where(
                ScheduledJob.project_id == project_id,
                ScheduledJob.kind == config["kind"],
            )
        ).first()
        if row is None:
            row = ScheduledJob(
                project_id=project_id,
                **config,
            )
        else:
            for key, value in config.items():
                setattr(row, key, value)
        row.next_run_at = self._next_run(config) if enabled else None
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        self._reconcile(row.project_id, row.id)
        return Envelope(data=self._out(row), project_id=project_id)

    def toggle(
        self,
        job_id: int,
        *,
        enabled: bool,
        project_id: int,
    ) -> Envelope[ScheduledJobOut]:
        ProjectRepository(self._target).require_available(project_id, reserve=True)
        row = self._get(project_id, job_id)
        if enabled:
            self.validate_configuration(
                project_id,
                {
                    **{key: getattr(row, key) for key in ScheduleConfiguration.model_fields},
                    "enabled": True,
                },
            )
        row.enabled = enabled
        row.next_run_at = (
            self._next_run(
                {
                    "cron_expr": row.cron_expr,
                    "timezone": row.timezone,
                }
            )
            if enabled
            else None
        )
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        self._reconcile(project_id, job_id)
        return Envelope(data=self._out(row), project_id=project_id)

    def _get(self, project_id: int, job_id: int) -> ScheduledJob:
        self._require_tenant_project(project_id)
        row = self._s.get(ScheduledJob, job_id)
        if row is None or row.project_id != project_id:
            raise NotFoundError(
                f"scheduled job {job_id} not found in project {project_id}",
                data={"project_id": project_id, "job_id": job_id},
            )
        return row

    def remove(self, job_id: int, *, project_id: int) -> Envelope[ScheduleRemovalOut]:
        row = self._get(project_id, job_id)
        self._s.delete(row)
        self._s.commit()
        self._reconcile(project_id, job_id)
        return Envelope(
            data=ScheduleRemovalOut(project_id=project_id, job_id=job_id), project_id=project_id
        )

    def _reconcile(self, project_id: int, job_id: int | None) -> None:
        # Daemon-owned seam; every adapter also reaches it via this repository.
        reconcile = self._s.info.get("operation_services", {}).get("schedule_reconcile")
        if reconcile is not None:
            reconcile(project_id=project_id, job_id=job_id)

    @staticmethod
    def _next_run(config: dict[str, Any]) -> datetime | None:
        trigger = CronTrigger.from_crontab(
            config["cron_expr"], timezone=ZoneInfo(config["timezone"])
        )
        next_fire = trigger.get_next_fire_time(None, datetime.now(UTC))
        return next_fire.astimezone(UTC).replace(tzinfo=None) if next_fire else None

    def validate_configuration(
        self, project_id: int, config: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Read-only main-thread preflight, without workflow input or role resolution."""
        from stackos.project_setup_execution import resolve_preferences
        from stackos.workflows.run_plan_schema import ensure_run_plan_has_no_secrets
        from stackos.workflows.template_loader import WorkflowTemplateLoader

        try:
            ensure_run_plan_has_no_secrets(config)
            parsed = ScheduleConfiguration.model_validate(config)
        except (ValueError, SchemaValidationError) as exc:
            raise ValidationError(f"Invalid schedule configuration: {exc}") from None
        try:
            CronTrigger.from_crontab(parsed.cron_expr, timezone=ZoneInfo(parsed.timezone or "UTC"))
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValidationError(f"Invalid schedule cron/timezone: {exc}") from None
        execution = (
            parsed.execution_json.model_dump(exclude_none=True) if parsed.execution_json else {}
        )
        project = ProjectRepository(self._target).get(project_id)
        # A supplied workflow is a method reference, not a concrete run.
        if parsed.template_key:
            WorkflowTemplateLoader(self._target).describe_template(
                key=parsed.template_key, project_id=project_id, repo_root=project.project_dir
            )
        connection = None
        if self._s.info.get("server_environment_id") is not None and execution.get("connection_id"):
            from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

            connection = LocalRuntimeConnectionRepository(self._target).owned(
                project_id, execution["connection_id"]
            )
        if not parsed.enabled:
            return None
        missing = [key for key in ("name", "timezone", "goal") if not getattr(parsed, key)]
        if missing:
            raise ValidationError(
                "Schedule needs setup: " + ", ".join(missing), data={"missing_fields": missing}
            )
        if self._s.info.get("server_environment_id") is not None:
            from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

            if connection is None:
                raise ValidationError("Server schedules require a connected computer")
            if LocalRuntimeConnectionRepository.public(connection)["status"] != "authorized":
                raise ValidationError("Computer authorization unavailable")
            selection = resolve_preferences(
                self._s,
                project_id,
                {"host_key": execution["host_key"]} if execution.get("host_key") else {},
                validate_selection=False,
                fallback_host_key="codex",
            )
            return {**selection, "connection_id": execution["connection_id"]}
        if execution.get("connection_id"):
            raise ValidationError("Connected schedules require the selected server")
        if not project.project_dir:
            raise ValidationError(
                project.project_folder_issue or "Select the project folder in project setup"
            )
        directory = Path(project.project_dir)
        if (
            execution.get("project_dir")
            and Path(execution["project_dir"]).expanduser().resolve() != directory
        ):
            raise ValidationError(
                "Saved automation folder differs from project setup. "
                "Confirm the configured project folder before saving."
            )
        # Use the same saved main-agent choices as setup. A schedule's explicit
        # host remains authoritative; with no preference keep the legacy Codex
        # fallback rather than setup's available-host discovery.
        selection = resolve_preferences(
            self._s,
            project_id,
            {"host_key": execution["host_key"]} if execution.get("host_key") else {},
            fallback_host_key="codex",
        )
        host_key = selection["host_key"]
        reference = execution.get("mcp_config_ref")
        if reference is not None:
            if host_key != "codex":
                raise ValidationError("Task MCP configuration is unsupported by this host")
            from stackos.host_mcp.adapters.codex import task_mcp_overrides

            try:
                reference, _ = task_mcp_overrides(directory, reference)
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
        return {
            **selection,
            "project_dir": str(directory),
            **({"mcp_config_ref": reference} if reference is not None else {}),
        }

    def _out(self, row: ScheduledJob) -> ScheduledJobOut:
        out = ScheduledJobOut.model_validate(row)
        try:
            self.validate_configuration(
                row.project_id,
                {
                    **{key: getattr(row, key) for key in ScheduleConfiguration.model_fields},
                    "enabled": True,
                },
            )
        except (ValidationError, NotFoundError) as exc:
            out.setup_issue = exc.detail
        return out

    def runs(
        self,
        *,
        project_id: int,
        schedule_id: int | None = None,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[ScheduledRunOut]:
        ProjectRepository(self._target).get(project_id)
        statement = select(AgentRequest).where(
            AgentRequest.project_id == project_id,
            AgentRequest.source_kind == "schedule",
            AgentRequest.metadata_json["schedule_id"].as_integer().is_not(None),  # type: ignore[index]
        )
        if schedule_id is not None:
            statement = statement.where(
                AgentRequest.metadata_json["schedule_id"].as_integer() == schedule_id,  # type: ignore[index]
            )
        return cursor_paginate_desc(
            self._s,
            statement,
            id_col=col(AgentRequest.id),
            limit=limit,
            after_id=after_id,
            converter=self._run_out,
        )

    def _run_out(self, request: AgentRequest) -> ScheduledRunOut:
        from stackos.repositories.agent_requests import AgentRequestRepository
        from stackos.repositories.tracker import TrackerRepository

        assert request.id is not None
        plan = self._s.get(RunPlan, request.run_plan_id) if request.run_plan_id else None
        if plan is not None and plan.project_id != request.project_id:
            plan = None
        run = self._s.get(Run, plan.run_id) if plan and plan.run_id else None
        tasks = (
            TrackerRepository(self._target)
            .get(
                project_id=request.project_id,
                run_plan_id=plan.id,
                include_graph=False,
            )
            .tasks
            if plan
            else []
        )
        task = (
            next(
                (task for task in tasks if (task.source_json or {}).get("run_plan_id") == plan.id),
                None,
            )
            if plan
            else None
        )
        metadata = request.metadata_json or {}
        observed = AgentRequestRepository(self._target).execution_evidence(
            project_id=request.project_id, request_id=request.id
        )
        native = observed["native_execution"]
        execution = (
            ScheduledNativeExecutionOut.model_validate(native["execution"]) if native else None
        )
        result = (native.get("result") or {}) if native else {}
        started = (
            datetime.fromisoformat(execution.started_at).replace(tzinfo=None)
            if execution
            else (
                (task.started_at if task else None)
                or (plan.started_at if plan else None)
                or request.claimed_at
            )
        )
        ended = (
            datetime.fromisoformat(native["finished_at"]).replace(tzinfo=None)
            if native and native.get("finished_at")
            else (
                (task.completed_at if task else None)
                or (plan.completed_at if plan else None)
                or request.completed_at
            )
        )
        return ScheduledRunOut(
            project_id=request.project_id,
            request_id=request.id,
            schedule_id=metadata["schedule_id"],
            schedule_name=metadata.get("schedule_name") or request.title,
            template_key=plan.template_key if plan else metadata.get("template_key"),
            workflow_title=plan.title if plan else None,
            run_plan_id=plan.id if plan else None,
            run_id=run.id if run and run.project_id == request.project_id else None,
            task_key=task.key if task else None,
            status=request.status.value
            if native or not plan
            else (task.status.value if task else plan.status.value),
            request_status=request.status.value,
            started_at=started,
            ended_at=ended,
            duration_seconds=(
                max(0, (ended - started).total_seconds()) if started and ended else None
            )
            if native
            else (task.work_duration.total_seconds if task and task.work_duration else None),
            work_duration=task.work_duration if task and not native else None,
            # A main-thread total never includes a linked task's child invocations.
            agent_stats=task.agent_stats if task and not native else None,
            active_execution=observed["active_execution"]
            if native
            else (task.active_execution if task else None),
            native_execution=execution,
            outcome_status=result.get("status"),
            summary=result.get("summary"),
            error=(native.get("error") if native else None) or metadata.get("schedule_error"),
            usage=native.get("usage") if native else None,
        )


__all__ = [
    "IntegrationBudgetOut",
    "IntegrationBudgetRepository",
    "IntegrationCredentialOut",
    "IntegrationCredentialRepository",
    "ProjectOut",
    "ProjectRepository",
    "ScheduledJobOut",
    "ScheduledJobRepository",
]
