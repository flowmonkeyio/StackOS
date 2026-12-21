"""Alembic migration helpers shared by CLI and daemon startup."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine


@dataclass(frozen=True)
class MigrationResult:
    """Outcome of an upgrade-to-head attempt."""

    stamped_existing_schema: bool = False
    already_at_head: bool = False


def _alembic_ini_path() -> Path:
    return Path(__file__).resolve().parents[2] / "alembic.ini"


def alembic_config(settings: Settings) -> Config:
    """Build an Alembic config pinned to the configured SQLite database."""
    repo_root = Path(__file__).resolve().parents[2]
    cfg_path = _alembic_ini_path()
    migrations_path = Path(__file__).resolve().parent / "migrations"
    cfg = Config(str(cfg_path)) if cfg_path.exists() else Config()
    cfg.set_main_option("script_location", str(migrations_path))
    cfg.set_main_option("prepend_sys_path", str(repo_root))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{settings.db_path}")
    cfg.attributes["stackos_settings"] = settings
    return cfg


def migration_settings() -> Settings:
    """Use the same installation for migration data and crypto as for its DB.

    Programmatic startup/CLI callers pin Settings on the Alembic config.
    Standalone Alembic retains its normal environment-based configuration.
    Never reread ambient paths when the caller selected an installation.
    """
    from alembic import context

    config = getattr(context, "config", None)
    if config is not None and "stackos_settings" in config.attributes:
        settings = config.attributes["stackos_settings"]
        if not isinstance(settings, Settings):
            raise TypeError("Migration settings must be a Settings instance.")
        return settings
    return get_settings()


def _stamp_create_all_schema_if_needed(settings: Settings, cfg: Config) -> bool:
    """Stamp a daemon-created schema that predates Alembic version tracking.

    Early/dev installs can have a fully materialised schema from
    ``SQLModel.metadata.create_all`` but no ``alembic_version`` table. Running
    ``upgrade head`` from base would then fail on the first ``CREATE TABLE``.
    Retain the known pre-catalog baseline, then let the normal catalog
    migrations complete both missing and older tables before claiming head.
    """
    if not settings.db_path.exists():
        return False

    required_tables = {
        "projects",
        "runs",
        "plugins",
        "resources",
        "auth_providers",
        "workflow_templates",
        "run_plans",
        "action_calls",
        "workspace_bindings",
    }
    engine = make_engine(settings.db_path)
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            if inspector.has_table("alembic_version"):
                row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
                current = row[0] if row else None
                if current not in {None, "0001_initial_empty"}:
                    return False
            if not required_tables <= set(inspector.get_table_names()):
                return False
        # Stamping skips data migrations as well as DDL. Apply this one-time
        # data repair through its canonical owner before recording head. Its
        # audit marker makes a lost stamp/retry safe; failure leaves the old
        # version eligible for retry rather than silently claiming completion.
        from sqlmodel import Session

        from stackos.repositories.tracker.ordering import normalize_default_columns
        from stackos.repositories.tracker.receipt_projection import initialize_receipt_projection

        with engine.begin() as connection:
            initialize_receipt_projection(connection)
            with Session(bind=connection) as session:
                normalize_default_columns(session)
                session.flush()
    finally:
        engine.dispose()

    # create_all/checkfirst cannot add columns to an existing catalog. Replay
    # its canonical additive migrations rather than bypassing them with a head
    # stamp. Both tolerate already-created tables and lost revision stamps.
    command.stamp(cfg, "0043_automations_homes_merge")
    return True


def upgrade_to_head(settings: Settings) -> MigrationResult:
    """Upgrade the configured database to Alembic head.

    Handles pre-Alembic create_all-shaped local databases before invoking
    Alembic's normal upgrade machinery, so fresh and existing local installs
    land on a version-tracked schema.
    """
    settings.ensure_dirs()
    cfg = alembic_config(settings)
    if settings.db_path.exists():
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(cfg).get_current_head()
        if head is not None and current_alembic_version(settings) == head:
            return MigrationResult(stamped_existing_schema=False, already_at_head=True)
    stamped = _stamp_create_all_schema_if_needed(settings, cfg)
    command.upgrade(cfg, "head")
    return MigrationResult(stamped_existing_schema=stamped, already_at_head=False)


def current_alembic_version(settings: Settings) -> str | None:
    """Return the current version row, or None when version tracking is absent."""
    if not settings.db_path.exists():
        return None
    import sqlite3
    from contextlib import closing

    try:
        uri = f"{settings.db_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            table_row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone()
            if table_row is None:
                return None
            row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
            return str(row[0]) if row and row[0] is not None else None
    except sqlite3.Error:
        return None


__all__ = [
    "MigrationResult",
    "alembic_config",
    "current_alembic_version",
    "upgrade_to_head",
]
