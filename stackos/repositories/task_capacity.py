"""Project-owned admission limits; reads never materialize default rows."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import select

from stackos.db.model_tracker import TaskDeliveryCapacity
from stackos.repositories.base import BaseRepository, ValidationError
from stackos.repositories.project_access import (
    require_project,
    server_environment_id,
    user_principal,
)

DEFAULT_TASK_CAPACITY = 3
MAX_TASK_CAPACITY = 32
MAX_CAPACITY_UPDATES = 100


class TaskCapacityRepository(BaseRepository):
    """Persist and read per-project concurrent task delivery limits."""

    def configured_limit(self, project_id: int) -> int:
        require_project(self._target, project_id)
        value = self._s.exec(
            select(TaskDeliveryCapacity.concurrent_tasks).where(
                TaskDeliveryCapacity.project_id == project_id
            )
        ).first()
        return value if value is not None else DEFAULT_TASK_CAPACITY

    def save_limits(self, updates: dict[int, int]) -> list[int]:
        """Commit only changed rows together. The caller drains after this returns."""
        if not 1 <= len(updates) <= MAX_CAPACITY_UPDATES:
            raise ValidationError("Provide between 1 and 100 project capacity updates")
        for project_id, limit in updates.items():
            if type(project_id) is not int or project_id <= 0:
                raise ValidationError("project_id must be a positive integer")
            if type(limit) is not int or not 1 <= limit <= MAX_TASK_CAPACITY:
                raise ValidationError("max_concurrent_tasks must be an integer from 1 through 32")
        try:
            self._lock_capacity_updates(list(updates.keys()))
            current = {project_id: self.configured_limit(project_id) for project_id in updates}
            changed = [
                project_id for project_id, limit in updates.items() if current[project_id] != limit
            ]
            dialect_name = self._s.connection().dialect.name
            insert_fn: Any = pg_insert if dialect_name == "postgresql" else sqlite_insert
            for project_id in changed:
                statement = insert_fn(TaskDeliveryCapacity).values(
                    project_id=project_id, concurrent_tasks=updates[project_id]
                )
                self._s.execute(
                    statement.on_conflict_do_update(
                        index_elements=["project_id"],
                        set_={"concurrent_tasks": updates[project_id]},
                    )
                )
            self._s.commit()
            return changed
        except Exception:
            self._s.rollback()
            raise

    def _lock_capacity_updates(self, project_ids: Sequence[int] = ()) -> None:
        """Serialize read/compare/write across concurrent sessions.

        Uses the same per-owner PostgreSQL advisory lock namespace and key
        (``STKD`` / ``delivery-admission:...``) as delivery admission so
        capacity updates serialize against ``queue_delivery`` and
        ``reserve_delivery``.
        """
        from stackos.db.models import Project
        from stackos.delivery.capacity import lock_tenant_delivery_admission

        bind = self._s.get_bind()
        if bind.dialect.name == "postgresql":
            principal = user_principal(self._target)
            env_id = server_environment_id(self._target)
            if principal is not None:
                lock_tenant_delivery_admission(
                    self._s,
                    environment_id=principal.environment_id,
                    owner_user_id=principal.user_id,
                )
            elif env_id is not None:
                owners = sorted(
                    {
                        (project.environment_id, project.owner_user_id)
                        for pid in sorted(set(project_ids))
                        if (project := self._s.get(Project, pid)) is not None
                        and project.environment_id
                        and project.owner_user_id
                    }
                )
                for owner_env, owner_user in owners:
                    lock_tenant_delivery_admission(
                        self._s,
                        environment_id=owner_env,
                        owner_user_id=owner_user,
                    )
            else:
                lock_tenant_delivery_admission(
                    self._s,
                    environment_id=None,
                    owner_user_id=None,
                )
        else:
            has_dirty = bool(self._s.new or self._s.dirty or self._s.deleted)
            if not has_dirty and self._s.in_transaction():
                self._s.rollback()
            connection = self._s.connection()
            driver = connection.connection.driver_connection
            if not has_dirty and (driver is None or not driver.in_transaction):
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                connection.execute(
                    text(
                        "UPDATE task_delivery_capacity "
                        "SET concurrent_tasks = concurrent_tasks WHERE 1 = 0"
                    )
                )
        self._s.expire_all()


__all__ = [
    "DEFAULT_TASK_CAPACITY",
    "MAX_CAPACITY_UPDATES",
    "MAX_TASK_CAPACITY",
    "TaskCapacityRepository",
]
