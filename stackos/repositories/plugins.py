"""StackOS plugin/catalog repository."""

from __future__ import annotations

import threading
import weakref
from _thread import LockType
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, ClassVar, TypeVar, cast

from pydantic import BaseModel, ConfigDict
from sqlalchemy import event, null
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer
from sqlmodel import Session, col, select

from stackos.action_availability import ActionAvailabilityOut, ActionExposureOut
from stackos.db.models import (
    Action,
    Capability,
    Plugin,
    PluginSource,
    ProjectPlugin,
    Provider,
    Resource,
)
from stackos.execution_context import ExecutionContext
from stackos.generated_inventory import (
    generated_action_public_key,
    generated_action_visible_for_project,
)
from stackos.plugins.manifest import (
    PluginManifest,
    get_builtin_plugin_manifest_snapshot,
    plugin_sort_key,
)
from stackos.repositories.base import BaseRepository, ConflictError, Envelope, NotFoundError
from stackos.repositories.plugin_manifest_sync import sync_plugin_manifest
from stackos.repositories.project_access import require_project, server_environment_id
from stackos.repositories.resources import ResourceOut

# Fixed signed int64 key ("STKOSPLG") for cross-process PostgreSQL manifest sync.
_BUILTIN_SYNC_ADVISORY_LOCK_KEY = 6004547380886096967
_STRICT_OPT_IN_PLUGINS = frozenset({"finance"})
_PENDING_BUILTIN_SYNC_INFO_KEY = "_stackos_pending_builtin_plugin_sync"


def _tx_was_rolled_back(
    owning_tx: Any,
    previous_transaction: Any,
    *,
    session: Session,
) -> bool:
    if not session.in_transaction():
        return True
    tx = owning_tx
    while tx is not None:
        if tx is previous_transaction:
            return True
        tx = getattr(tx, "parent", None)
    return False


def _on_plugin_sync_session_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return
    pending: list[dict[str, Any]] | None = session.info.get(_PENDING_BUILTIN_SYNC_INFO_KEY)
    if not pending:
        return
    entries = list(pending)
    pending.clear()
    with PluginRepository._builtin_sync_lock:
        for entry in entries:
            bind = entry["bind"]
            if isinstance(bind, Engine) or not bind.in_transaction():
                PluginRepository._builtin_sync_generations[entry["engine"]] = entry["generation"]


def _on_plugin_sync_session_rollback(session: Session, previous_transaction: Any) -> None:
    pending: list[dict[str, Any]] | None = session.info.get(_PENDING_BUILTIN_SYNC_INFO_KEY)
    if not pending:
        return
    remaining: list[dict[str, Any]] = []
    rolled_back_entries: list[dict[str, Any]] = []
    for entry in pending:
        if _tx_was_rolled_back(entry["tx"], previous_transaction, session=session):
            rolled_back_entries.append(entry)
        else:
            remaining.append(entry)
    pending[:] = remaining
    for entry in rolled_back_entries:
        for repo in list(entry["repos"]):
            repo._builtin_plugins_generation = None
            repo._disabled_plugin_ids_cache.clear()
            repo._connector_keys_cache = None


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


def _required_id(value: int | None) -> int:
    if value is None:
        raise RuntimeError("expected persisted row id")
    return int(value)


def _group_by_plugin_slug(rows: Sequence[Any]) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(row.plugin_slug, []).append(row)
    return grouped


class PluginOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    version: str
    description: str
    source: PluginSource
    manifest_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    enabled_for_project: bool | None = None


class ProjectPluginOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    plugin_id: int
    plugin_slug: str
    enabled: bool
    config_json: dict[str, Any] | None
    enabled_at: datetime | None
    disabled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CapabilityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    plugin_id: int
    plugin_slug: str
    key: str
    name: str
    description: str
    kind: str
    config_json: dict[str, Any] | None


class ProviderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    plugin_id: int
    plugin_slug: str
    key: str
    name: str
    description: str
    auth_type: str
    config_json: dict[str, Any] | None


class ActionSummaryOut(BaseModel):
    """Schema-free catalog metadata with current canonical availability."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    plugin_id: int
    plugin_slug: str
    provider_id: int | None
    provider_key: str | None
    action_ref: str
    key: str
    name: str
    description: str
    capability_key: str | None
    risk_level: str
    connector_key: str | None = None
    operation: str
    requires_credential: bool = False
    allows_credential: bool = False
    budget_kind: str | None = None
    enforce_budget: bool = False
    availability: ActionAvailabilityOut
    exposure: ActionExposureOut


class ActionOut(ActionSummaryOut):
    input_schema_json: dict[str, Any]
    output_schema_json: dict[str, Any]
    config_json: dict[str, Any] | None


ActionProjection = TypeVar("ActionProjection", bound=ActionSummaryOut)


class PluginCatalogOut(BaseModel):
    plugin: PluginOut
    capabilities: list[CapabilityOut]
    providers: list[ProviderOut]
    actions: list[ActionOut]
    resources: list[ResourceOut]


class CatalogOut(BaseModel):
    plugins: list[PluginCatalogOut]


class PluginRepository(BaseRepository):
    """Repository for installed plugin manifests and project enablement."""

    _builtin_sync_generations: ClassVar[weakref.WeakKeyDictionary[Any, str]] = (
        weakref.WeakKeyDictionary()
    )
    _builtin_sync_lock: ClassVar[LockType] = threading.Lock()

    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        super().__init__(session_or_ctx)
        self._builtin_plugins_generation: str | None = None
        self._disabled_plugin_ids_cache: dict[int | None, set[int]] = {}
        self._connector_keys_cache: set[str] | None = None

    def sync_builtin_plugins(self) -> None:
        """Idempotently upsert built-in plugin manifests into catalog tables.

        Never commits or rolls back an outer caller transaction (whether staged
        or already flushed). Defers process-wide cache publication until outer
        commit and invalidates per-repo caches if the outer transaction rolls
        back.
        """
        caller_in_tx = bool(
            self._s.in_transaction() or self._s.new or self._s.dirty or self._s.deleted
        )
        snapshot = get_builtin_plugin_manifest_snapshot()
        if self._builtin_plugins_generation == snapshot.generation:
            return
        bind = self._s.get_bind()
        engine = getattr(bind, "engine", bind)
        with self._builtin_sync_lock:
            if self._builtin_sync_generations.get(engine) == snapshot.generation:
                self._builtin_plugins_generation = snapshot.generation
                return
            if caller_in_tx:
                if isinstance(bind, Engine) and bind.dialect.name == "postgresql":
                    env_id = server_environment_id(self._target)
                    with Session(bind) as sync_session:
                        if env_id is not None:
                            ExecutionContext.for_system(
                                purpose="builtin_plugin_sync",
                                process_role="server",
                                environment_id=env_id,
                            ).with_session(sync_session)
                        try:
                            connection = sync_session.connection()
                            connection.exec_driver_sql(
                                f"SELECT pg_advisory_xact_lock({_BUILTIN_SYNC_ADVISORY_LOCK_KEY})"
                            )
                            for manifest in snapshot.manifests:
                                sync_plugin_manifest(sync_session, manifest)
                            sync_session.commit()
                        except Exception:
                            sync_session.rollback()
                            raise
                    self._builtin_plugins_generation = snapshot.generation
                    self._builtin_sync_generations[engine] = snapshot.generation
                    return
                # Flush caller's staged writes into the outer uncommitted transaction so
                # SQLite emits BEGIN before SAVEPOINT; only the savepoint rolls back on error.
                self._s.flush()
                with self._s.begin_nested():
                    connection = self._s.connection()
                    if connection.dialect.name == "postgresql":
                        connection.exec_driver_sql(
                            f"SELECT pg_advisory_xact_lock({_BUILTIN_SYNC_ADVISORY_LOCK_KEY})"
                        )
                    for manifest in snapshot.manifests:
                        self._sync_manifest(manifest)
                    self._s.flush()
                # Do not record in process-wide cache until outer transaction commits,
                # and reset per-repo caches if the outer transaction rolls back.
                self._builtin_plugins_generation = snapshot.generation
                self._track_uncommitted_builtin_sync(bind, engine, snapshot.generation)
                return
            try:
                connection = self._s.connection()
                if connection.dialect.name == "postgresql":
                    connection.exec_driver_sql(
                        f"SELECT pg_advisory_xact_lock({_BUILTIN_SYNC_ADVISORY_LOCK_KEY})"
                    )
                for manifest in snapshot.manifests:
                    self._sync_manifest(manifest)
                self._s.commit()
            except Exception:
                self._s.rollback()
                raise
            self._builtin_plugins_generation = snapshot.generation
            if isinstance(bind, Engine) or not bind.in_transaction():
                self._builtin_sync_generations[engine] = snapshot.generation

    def _track_uncommitted_builtin_sync(self, bind: Any, engine: Any, generation: str) -> None:
        owning_tx = self._s.get_nested_transaction() or self._s.get_transaction()
        pending: list[dict[str, Any]] | None = self._s.info.get(_PENDING_BUILTIN_SYNC_INFO_KEY)
        if pending is None:
            pending = []
            self._s.info[_PENDING_BUILTIN_SYNC_INFO_KEY] = pending
            event.listen(self._s, "after_commit", _on_plugin_sync_session_commit)
            event.listen(self._s, "after_soft_rollback", _on_plugin_sync_session_rollback)
        for entry in pending:
            if (
                entry["tx"] is owning_tx
                and entry["engine"] is engine
                and entry["generation"] == generation
            ):
                entry["repos"].add(self)
                return
        repos: weakref.WeakSet[PluginRepository] = weakref.WeakSet()
        repos.add(self)
        pending.append(
            {
                "tx": owning_tx,
                "bind": bind,
                "engine": engine,
                "generation": generation,
                "repos": repos,
            }
        )

    def _sync_manifest(self, manifest: PluginManifest) -> None:
        sync_plugin_manifest(self._s, manifest)

    def list_plugins(
        self,
        *,
        project_id: int | None = None,
        compact: bool = False,
    ) -> list[PluginOut]:
        if project_id is not None:
            self._require_project(project_id)
        self.sync_builtin_plugins()
        enabled_by_plugin = self._enabled_map(project_id)
        rows = list(self._s.exec(select(Plugin)).all())
        rows = sorted(rows, key=lambda row: plugin_sort_key(row.slug, row.manifest_json))
        return [
            self._plugin_out(
                row,
                enabled_by_plugin.get(_required_id(row.id)),
                compact=compact,
            )
            for row in rows
        ]

    def get_plugin(self, slug: str, *, project_id: int | None = None) -> PluginOut:
        if project_id is not None:
            self._require_project(project_id)
        self.sync_builtin_plugins()
        row = self._get_plugin_row(slug)
        enabled = self._enabled_map(project_id).get(_required_id(row.id))
        return self._plugin_out(row, enabled)

    def enable(
        self,
        *,
        project_id: int,
        plugin_slug: str,
        config_json: dict[str, Any] | None = None,
    ) -> Envelope[ProjectPluginOut]:
        self._require_project(project_id)
        self.sync_builtin_plugins()
        plugin = self._get_plugin_row(plugin_slug)
        plugin_id = _required_id(plugin.id)
        row = self._s.exec(
            select(ProjectPlugin).where(
                ProjectPlugin.project_id == project_id,
                ProjectPlugin.plugin_id == plugin_id,
            )
        ).first()
        now = _utcnow()
        if row is None:
            row = ProjectPlugin(
                project_id=project_id,
                plugin_id=plugin_id,
                enabled=True,
                config_json=config_json,
                enabled_at=now,
            )
            self._s.add(row)
            try:
                self._s.commit()
            except IntegrityError:
                self._s.rollback()
                self._require_project(project_id)
                plugin = self._get_plugin_row(plugin_slug)
                row = self._s.exec(
                    select(ProjectPlugin).where(
                        ProjectPlugin.project_id == project_id,
                        ProjectPlugin.plugin_id == plugin_id,
                    )
                ).first()
                if row is None:
                    raise
                row.enabled = True
                if config_json is not None:
                    row.config_json = {**(row.config_json or {}), **config_json}
                row.enabled_at = now
                row.disabled_at = None
                row.updated_at = now
                self._s.add(row)
                self._s.commit()
        else:
            row.enabled = True
            if config_json is not None:
                row.config_json = {**(row.config_json or {}), **config_json}
            row.enabled_at = now
            row.disabled_at = None
            row.updated_at = now
            self._s.add(row)
            self._s.commit()
        self._s.refresh(row)
        self._disabled_plugin_ids_cache.clear()
        return Envelope(data=self._project_plugin_out(row, plugin), project_id=project_id)

    def get_project_config(self, *, project_id: int, plugin_slug: str) -> dict[str, Any]:
        """Read saved project configuration without synchronizing the plugin catalog."""
        self._require_project(project_id)
        row = self._s.exec(
            select(ProjectPlugin)
            .join(Plugin, col(ProjectPlugin.plugin_id) == col(Plugin.id))
            .where(ProjectPlugin.project_id == project_id, Plugin.slug == plugin_slug)
        ).first()
        return dict(row.config_json or {}) if row else {}

    def disable(self, *, project_id: int, plugin_slug: str) -> Envelope[ProjectPluginOut]:
        self._require_project(project_id)
        self.sync_builtin_plugins()
        plugin = self._get_plugin_row(plugin_slug)
        plugin_id = _required_id(plugin.id)
        row = self._s.exec(
            select(ProjectPlugin).where(
                ProjectPlugin.project_id == project_id,
                ProjectPlugin.plugin_id == plugin_id,
            )
        ).first()
        now = _utcnow()
        if row is None:
            if plugin.slug in _STRICT_OPT_IN_PLUGINS:
                raise ConflictError(
                    "plugin is not enabled for project",
                    data={"project_id": project_id, "plugin_slug": plugin_slug},
                )
            row = ProjectPlugin(
                project_id=project_id,
                plugin_id=plugin_id,
                enabled=False,
                config_json=None,
                enabled_at=None,
                disabled_at=now,
            )
            # Bypass the column's Python-side default=_utcnow so INSERT stores NULL.
            row.enabled_at = cast(Any, null())
            self._s.add(row)
            try:
                self._s.commit()
            except IntegrityError:
                self._s.rollback()
                self._require_project(project_id)
                plugin = self._get_plugin_row(plugin_slug)
                row = self._s.exec(
                    select(ProjectPlugin).where(
                        ProjectPlugin.project_id == project_id,
                        ProjectPlugin.plugin_id == plugin_id,
                    )
                ).first()
                if row is None:
                    raise
                row.enabled = False
                row.disabled_at = now
                row.updated_at = now
                self._s.add(row)
                self._s.commit()
        else:
            row.enabled = False
            row.disabled_at = now
            row.updated_at = now
            self._s.add(row)
            self._s.commit()
        self._s.refresh(row)
        self._disabled_plugin_ids_cache.clear()
        return Envelope(data=self._project_plugin_out(row, plugin), project_id=project_id)

    def list_capabilities(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[CapabilityOut]:
        self.sync_builtin_plugins()
        stmt = select(Capability).join(Plugin, col(Capability.plugin_id) == col(Plugin.id))
        if plugin_slug is not None:
            stmt = stmt.where(col(Plugin.slug) == plugin_slug)
        capabilities = self._s.exec(stmt.order_by(col(Capability.key).asc())).all()
        plugins = self._plugins_by_id({row.plugin_id for row in capabilities})
        rows = [(row, plugins[row.plugin_id]) for row in capabilities if row.plugin_id in plugins]
        rows = self._filter_project_enabled(rows, project_id=project_id)
        rows.sort(key=lambda row: (*plugin_sort_key(row[1].slug, row[1].manifest_json), row[0].key))
        return [self._capability_out(capability, plugin) for capability, plugin in rows]

    def get_capability(self, *, key: str, plugin_slug: str | None = None) -> CapabilityOut:
        rows = [c for c in self.list_capabilities(plugin_slug=plugin_slug) if c.key == key]
        if not rows:
            raise NotFoundError(f"capability {key!r} not found")
        if len(rows) > 1 and plugin_slug is None:
            raise ConflictError(
                "capability key is ambiguous; pass plugin_slug",
                data={"key": key, "plugin_slugs": sorted(r.plugin_slug for r in rows)},
            )
        return rows[0]

    def list_providers(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[ProviderOut]:
        self.sync_builtin_plugins()
        stmt = select(Provider).join(Plugin, col(Provider.plugin_id) == col(Plugin.id))
        if plugin_slug is not None:
            stmt = stmt.where(col(Plugin.slug) == plugin_slug)
        providers = self._s.exec(stmt.order_by(col(Provider.key).asc())).all()
        plugins = self._plugins_by_id({row.plugin_id for row in providers})
        rows = [(row, plugins[row.plugin_id]) for row in providers if row.plugin_id in plugins]
        rows = self._filter_project_enabled(rows, project_id=project_id)
        rows.sort(key=lambda row: (*plugin_sort_key(row[1].slug, row[1].manifest_json), row[0].key))
        return [self._provider_out(provider, plugin) for provider, plugin in rows]

    def get_provider(self, *, key: str, plugin_slug: str | None = None) -> ProviderOut:
        rows = [p for p in self.list_providers(plugin_slug=plugin_slug) if p.key == key]
        if not rows:
            raise NotFoundError(f"provider {key!r} not found")
        if len(rows) > 1 and plugin_slug is None:
            raise ConflictError(
                "provider key is ambiguous; pass plugin_slug",
                data={"key": key, "plugin_slugs": sorted(r.plugin_slug for r in rows)},
            )
        return rows[0]

    def list_actions(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[ActionOut]:
        return self._list_actions(ActionOut, plugin_slug=plugin_slug, project_id=project_id)

    def list_action_summaries(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[ActionSummaryOut]:
        return self._list_actions(ActionSummaryOut, plugin_slug=plugin_slug, project_id=project_id)

    def _list_actions(
        self,
        output_type: type[ActionProjection],
        *,
        plugin_slug: str | None,
        project_id: int | None,
    ) -> list[ActionProjection]:
        self.sync_builtin_plugins()
        if project_id is not None:
            self._require_project(project_id)
        stmt = select(Action).join(Plugin, col(Action.plugin_id) == col(Plugin.id))
        if output_type is ActionSummaryOut:
            stmt = stmt.options(
                defer(cast(Any, Action.input_schema_json)),
                defer(cast(Any, Action.output_schema_json)),
            )
        if plugin_slug is not None:
            stmt = stmt.where(col(Plugin.slug) == plugin_slug)
        actions = self._s.exec(stmt.order_by(col(Action.key).asc())).all()
        # A joined catalog repeats the entire plugin manifest JSON for every
        # action. Read each parent once while retaining current database state.
        plugins = self._plugins_by_id({action.plugin_id for action in actions})
        provider_ids = {action.provider_id for action in actions if action.provider_id is not None}
        providers = {
            provider.id: provider
            for provider in self._s.exec(
                select(Provider).where(col(Provider.id).in_(provider_ids))
            ).all()
        }
        rows = [
            (action, plugins[action.plugin_id], providers.get(action.provider_id))
            for action in actions
            if action.plugin_id in plugins
        ]
        rows = self._filter_project_enabled(rows, project_id=project_id)
        rows = [
            row
            for row in rows
            if generated_action_visible_for_project(
                config_json=row[0].config_json,
                project_id=project_id,
                action_key=row[0].key,
            )
        ]
        rows = _dedupe_generated_public_action_rows(rows)
        rows.sort(key=lambda row: (*plugin_sort_key(row[1].slug, row[1].manifest_json), row[0].key))
        availability_context = self._action_availability_context(project_id)
        connector_keys = self._connector_keys()
        return [
            self._action_projection(
                action,
                plugin,
                provider,
                output_type=output_type,
                project_id=project_id,
                availability_context=availability_context,
                connector_keys=connector_keys,
            )
            for action, plugin, provider in rows
        ]

    def get_action(
        self,
        *,
        key: str,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> ActionOut:
        rows = [
            action
            for action in self.list_actions(plugin_slug=plugin_slug, project_id=project_id)
            if action.key == key
        ]
        if not rows:
            raise NotFoundError(f"action {key!r} not found")
        if len(rows) > 1 and plugin_slug is None:
            raise ConflictError(
                "action key is ambiguous; pass plugin_slug",
                data={"key": key, "plugin_slugs": sorted(r.plugin_slug for r in rows)},
            )
        return rows[0]

    def list_resources(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[ResourceOut]:
        self.sync_builtin_plugins()
        stmt = select(Resource, Plugin).join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
        if plugin_slug is not None:
            stmt = stmt.where(col(Plugin.slug) == plugin_slug)
        rows = list(self._s.exec(stmt.order_by(col(Resource.key).asc())).all())
        rows = self._filter_project_enabled(rows, project_id=project_id)
        rows.sort(key=lambda row: (*plugin_sort_key(row[1].slug, row[1].manifest_json), row[0].key))
        return [self._resource_out(resource, plugin) for resource, plugin in rows]

    def catalog(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> CatalogOut:
        if project_id is not None:
            self._require_project(project_id)
        self.sync_builtin_plugins()
        plugins = (
            [self.get_plugin(plugin_slug, project_id=project_id)]
            if plugin_slug
            else self.list_plugins(project_id=project_id)
        )
        disabled_plugin_ids = self._disabled_plugin_ids(project_id)
        if disabled_plugin_ids:
            plugins = [plugin for plugin in plugins if plugin.id not in disabled_plugin_ids]
        capabilities_by_plugin = _group_by_plugin_slug(
            self.list_capabilities(plugin_slug=plugin_slug, project_id=project_id)
        )
        providers_by_plugin = _group_by_plugin_slug(
            self.list_providers(plugin_slug=plugin_slug, project_id=project_id)
        )
        actions_by_plugin = _group_by_plugin_slug(
            self.list_actions(plugin_slug=plugin_slug, project_id=project_id)
        )
        resources_by_plugin = _group_by_plugin_slug(
            self.list_resources(plugin_slug=plugin_slug, project_id=project_id)
        )
        catalogs = [
            PluginCatalogOut(
                plugin=plugin,
                capabilities=capabilities_by_plugin.get(plugin.slug, []),
                providers=providers_by_plugin.get(plugin.slug, []),
                actions=actions_by_plugin.get(plugin.slug, []),
                resources=resources_by_plugin.get(plugin.slug, []),
            )
            for plugin in plugins
        ]
        return CatalogOut(plugins=catalogs)

    def _require_project(self, project_id: int) -> None:
        require_project(self._target, project_id)

    def _get_plugin_row(self, slug: str) -> Plugin:
        row = self._s.exec(select(Plugin).where(Plugin.slug == slug)).first()
        if row is None:
            raise NotFoundError(f"plugin {slug!r} not found")
        return row

    def _plugins_by_id(self, plugin_ids: set[int]) -> dict[int, Plugin]:
        """Decode each current parent once, rather than once per joined child."""
        return {
            _required_id(plugin.id): plugin
            for plugin in self._s.exec(select(Plugin).where(col(Plugin.id).in_(plugin_ids))).all()
        }

    def _enabled_map(self, project_id: int | None) -> dict[int, bool | None]:
        if project_id is None:
            return {}
        self._require_project(project_id)
        rows = self._s.exec(
            select(ProjectPlugin).where(ProjectPlugin.project_id == project_id)
        ).all()
        return {row.plugin_id: row.enabled for row in rows}

    def _disabled_plugin_ids(self, project_id: int | None) -> set[int]:
        if project_id is None:
            return set()
        self._require_project(project_id)
        cached = self._disabled_plugin_ids_cache.get(project_id)
        if cached is not None:
            return cached
        disabled_ids = {
            row.plugin_id
            for row in self._s.exec(
                select(ProjectPlugin).where(
                    col(ProjectPlugin.project_id) == project_id,
                    col(ProjectPlugin.enabled).is_(False),
                )
            ).all()
        }
        self._disabled_plugin_ids_cache[project_id] = disabled_ids
        return disabled_ids

    def _filter_project_enabled(
        self,
        rows: Sequence[Any],
        *,
        project_id: int | None,
    ) -> list[Any]:
        disabled_plugin_ids = self._disabled_plugin_ids(project_id)
        if not disabled_plugin_ids:
            return list(rows)
        return [row for row in rows if row[1].id not in disabled_plugin_ids]

    def _action_availability_context(self, project_id: int | None) -> Any:
        from stackos.action_availability import build_action_availability_context

        return build_action_availability_context(self._target, project_id=project_id)

    def _connector_keys(self) -> set[str]:
        if self._connector_keys_cache is None:
            from stackos.actions.connectors import DEFAULT_ACTION_CONNECTORS

            self._connector_keys_cache = set(DEFAULT_ACTION_CONNECTORS.list_keys())
        return self._connector_keys_cache

    def _plugin_out(
        self,
        row: Plugin,
        enabled_for_project: bool | None,
        *,
        compact: bool = False,
    ) -> PluginOut:
        # Select the compact payload before output validation, rather than
        # constructing the entire manifest only to discard it afterward.
        manifest: dict[str, Any] = (
            {
                key: row.manifest_json[key]
                for key in ("display_order", "ui")
                if key in row.manifest_json
            }
            if compact
            else row.manifest_json
        )
        return PluginOut(
            id=_required_id(row.id),
            slug=row.slug,
            name=row.name,
            version=row.version,
            description=row.description,
            source=row.source,
            manifest_json=manifest,
            created_at=row.created_at,
            updated_at=row.updated_at,
            enabled_for_project=enabled_for_project,
        )

    def _project_plugin_out(self, row: ProjectPlugin, plugin: Plugin) -> ProjectPluginOut:
        assert row.id is not None and row.plugin_id is not None
        return ProjectPluginOut(
            id=row.id,
            project_id=row.project_id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug,
            enabled=row.enabled,
            config_json=row.config_json,
            enabled_at=row.enabled_at,
            disabled_at=row.disabled_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _capability_out(self, row: Capability, plugin: Plugin) -> CapabilityOut:
        assert row.id is not None and row.plugin_id is not None
        return CapabilityOut(
            id=row.id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug,
            key=row.key,
            name=row.name,
            description=row.description,
            kind=row.kind,
            config_json=row.config_json,
        )

    def _provider_out(self, row: Provider, plugin: Plugin) -> ProviderOut:
        assert row.id is not None and row.plugin_id is not None
        return ProviderOut(
            id=row.id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug,
            key=row.key,
            name=row.name,
            description=row.description,
            auth_type=row.auth_type,
            config_json=row.config_json,
        )

    def _resource_out(self, row: Resource, plugin: Plugin) -> ResourceOut:
        assert row.id is not None and row.plugin_id is not None
        return ResourceOut(
            id=row.id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug,
            key=row.key,
            name=row.name,
            description=row.description,
            schema_data=row.schema_data,
            ui_schema_json=row.ui_schema_json,
            config_json=row.config_json,
        )

    def _action_projection(
        self,
        row: Action,
        plugin: Plugin,
        provider: Provider | None,
        *,
        output_type: type[ActionProjection],
        project_id: int | None = None,
        availability_context: Any | None = None,
        connector_keys: set[str] | None = None,
    ) -> ActionProjection:
        from stackos.action_availability import build_action_availability, build_action_exposure
        from stackos.actions.manifest import parse_action_manifest

        assert row.id is not None and row.plugin_id is not None
        include_schemas = output_type is ActionOut
        manifest = parse_action_manifest(
            action=row, plugin=plugin, provider=provider, include_schemas=include_schemas
        )
        availability = build_action_availability(
            self._target,
            manifest=manifest,
            connector_keys=connector_keys if connector_keys is not None else self._connector_keys(),
            project_id=project_id,
            provider_config_json=provider.config_json if provider is not None else None,
            context=availability_context,
        )
        exposure = build_action_exposure(
            availability,
            project_id=project_id,
            plugin_slug=plugin.slug,
            provider_key=provider.key if provider is not None else None,
            requires_credential=manifest.requires_credential,
            allows_credential=manifest.allows_credential,
        )
        schemas = (
            {
                "input_schema_json": row.input_schema_json,
                "output_schema_json": row.output_schema_json,
                "config_json": row.config_json,
            }
            if include_schemas
            else {}
        )
        return output_type(
            id=row.id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug,
            provider_id=row.provider_id,
            provider_key=provider.key if provider is not None else None,
            action_ref=manifest.action_ref,
            key=manifest.action_key,
            name=row.name,
            description=row.description,
            capability_key=row.capability_key,
            risk_level=row.risk_level,
            connector_key=manifest.connector_key,
            operation=manifest.operation,
            requires_credential=manifest.requires_credential,
            allows_credential=manifest.allows_credential,
            budget_kind=manifest.budget_kind,
            enforce_budget=manifest.enforce_budget,
            availability=availability,
            exposure=exposure,
            **schemas,
        )


def _dedupe_generated_public_action_rows(
    rows: list[tuple[Action, Plugin, Provider | None]],
) -> list[tuple[Action, Plugin, Provider | None]]:
    latest_by_public_ref: dict[tuple[str, str], tuple[Action, Plugin, Provider | None]] = {}
    for row in rows:
        action, plugin, _provider = row
        public_action_key = generated_action_public_key(action.config_json)
        if public_action_key is None:
            continue
        key = (plugin.slug, public_action_key)
        current = latest_by_public_ref.get(key)
        if current is None or _action_row_recency_key(action) > _action_row_recency_key(current[0]):
            latest_by_public_ref[key] = row

    deduped: list[tuple[Action, Plugin, Provider | None]] = []
    emitted_public_refs: set[tuple[str, str]] = set()
    for row in rows:
        action, plugin, _provider = row
        public_action_key = generated_action_public_key(action.config_json)
        if public_action_key is None:
            deduped.append(row)
            continue
        key = (plugin.slug, public_action_key)
        if key in emitted_public_refs:
            continue
        if latest_by_public_ref.get(key) == row:
            deduped.append(row)
            emitted_public_refs.add(key)
    return deduped


def _action_row_recency_key(action: Action) -> tuple[Any, Any, int]:
    return action.updated_at, action.created_at, int(action.id or 0)


__all__ = [
    "ActionOut",
    "CapabilityOut",
    "CatalogOut",
    "PluginCatalogOut",
    "PluginOut",
    "PluginRepository",
    "ProjectPluginOut",
    "ProviderOut",
    "ResourceOut",
]
