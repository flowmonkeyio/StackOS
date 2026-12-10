"""Scope projects.slug uniqueness per owner in server mode and NULL-owner in standalone."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0055_project_owner_slug_and_order_scope"
down_revision = "0054_online_current_merge"
branch_labels = None
depends_on = None


def _is_global_slug_index(index: Mapping[str, Any]) -> bool:
    cols = list(index.get("column_names") or [])
    if cols != ["slug"] or not bool(index.get("unique")):
        return False
    if index.get("name") in {"uq_projects_standalone_slug", "uq_projects_owner_env_slug"}:
        return False
    dialect_options = index.get("dialect_options")
    if isinstance(dialect_options, Mapping):
        if (
            dialect_options.get("sqlite_where") is not None
            or dialect_options.get("postgresql_where") is not None
        ):
            return False
    return True


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_indexes = inspector.get_indexes("projects")
    existing_uniques = inspector.get_unique_constraints("projects")

    slug_uniques = [
        name
        for constraint in existing_uniques
        if isinstance((name := constraint.get("name")), str)
        and list(constraint.get("column_names") or []) == ["slug"]
    ]
    if slug_uniques:
        with op.batch_alter_table("projects") as batch:
            for constraint_name in slug_uniques:
                batch.drop_constraint(constraint_name, type_="unique")

    for index in existing_indexes:
        index_name = index.get("name")
        if isinstance(index_name, str) and _is_global_slug_index(index):
            op.drop_index(index_name, table_name="projects")

    refreshed_names = {
        index["name"] for index in sa.inspect(bind).get_indexes("projects") if index.get("name")
    }
    if "ix_projects_slug" not in refreshed_names:
        op.create_index("ix_projects_slug", "projects", ["slug"], unique=False)
    if "uq_projects_owner_env_slug" not in refreshed_names:
        owner_predicate = sa.text("owner_user_id IS NOT NULL")
        op.create_index(
            "uq_projects_owner_env_slug",
            "projects",
            ["environment_id", "owner_user_id", "slug"],
            unique=True,
            sqlite_where=owner_predicate,
            postgresql_where=owner_predicate,
        )
    if "uq_projects_standalone_slug" not in refreshed_names:
        standalone_predicate = sa.text("owner_user_id IS NULL")
        op.create_index(
            "uq_projects_standalone_slug",
            "projects",
            ["slug"],
            unique=True,
            sqlite_where=standalone_predicate,
            postgresql_where=standalone_predicate,
        )


def downgrade() -> None:
    bind = op.get_bind()
    duplicate = bind.execute(
        sa.text("SELECT slug FROM projects GROUP BY slug HAVING COUNT(*) > 1 LIMIT 1")
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Refusing to downgrade projects.slug to global uniqueness while duplicate slugs exist"
        )
    existing_names = {
        index["name"] for index in sa.inspect(bind).get_indexes("projects") if index.get("name")
    }
    if "uq_projects_owner_env_slug" in existing_names:
        op.drop_index("uq_projects_owner_env_slug", table_name="projects")
    if "uq_projects_standalone_slug" in existing_names:
        op.drop_index("uq_projects_standalone_slug", table_name="projects")
    if "ix_projects_slug" in existing_names:
        op.drop_index("ix_projects_slug", table_name="projects")
    op.create_index("ix_projects_slug", "projects", ["slug"], unique=True)
