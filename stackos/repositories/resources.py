"""Generic StackOS resources and artifacts repositories."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from contextlib import ExitStack
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, update
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from stackos.artifacts import redact_secrets
from stackos.db.models import (
    Artifact,
    DurableActionArtifact,
    DurableActionItem,
    DurableActionItemStatus,
    DurableActionJob,
    Plugin,
    Project,
    ProjectPlugin,
    Resource,
    ResourceRecord,
)
from stackos.plugins.manifest import plugin_sort_key
from stackos.repositories.base import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    BaseRepository,
    ConflictError,
    Envelope,
    NotFoundError,
    Page,
    ValidationError,
)

ARTIFACT_ACTIVE_STATUSES = frozenset({"draft", "approved"})
ARTIFACT_STATUSES = frozenset({"draft", "approved", "superseded", "archived"})


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


def _normalise_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_PAGE_LIMIT
    if limit < 1:
        raise ValidationError("limit must be >= 1", data={"limit": limit})
    if limit > MAX_PAGE_LIMIT:
        raise ValidationError(
            f"limit must be <= {MAX_PAGE_LIMIT}",
            data={"limit": limit, "max": MAX_PAGE_LIMIT},
        )
    return limit


def _scalar_count(session: Session, statement: Any) -> int:
    raw = session.exec(statement).one()
    if isinstance(raw, tuple):
        return int(raw[0])
    try:
        return int(raw[0])
    except (KeyError, TypeError):
        pass
    return int(raw)


def _required_id(value: int | None) -> int:
    if value is None:
        raise RuntimeError("expected persisted row id")
    return int(value)


def _resource_schema_error_paths(error: Any) -> list[str]:
    path = "$"
    for part in error.absolute_path:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    if (
        error.validator == "required"
        and isinstance(error.instance, dict)
        and isinstance(error.validator_value, list)
    ):
        missing = [
            key
            for key in error.validator_value
            if isinstance(key, str) and key not in error.instance
        ]
        if missing:
            return [f"{path}.{key}" for key in missing]
    return [path]


def _resource_schema_error_message(error: Any) -> str:
    validator = str(error.validator or "schema")
    if validator == "required":
        return "required field is missing"
    if validator == "type":
        return f"expected type {error.validator_value!r}"
    if validator == "enum":
        return "value is not one of the allowed enum values"
    if validator == "const":
        return "value does not match the required constant"
    return f"value does not satisfy {validator}"


class ResourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    plugin_id: int
    plugin_slug: str
    key: str
    name: str
    description: str
    schema_data: dict[str, Any] = Field(
        validation_alias=AliasChoices("schema_json", "schema_data"),
        serialization_alias="schema_json",
    )
    ui_schema_json: dict[str, Any] | None
    config_json: dict[str, Any] | None


class ResourceRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    resource_id: int
    plugin_slug: str
    resource_key: str
    external_id: str | None
    title: str | None
    data_json: dict[str, Any]
    provenance_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class ResourceGetOut(BaseModel):
    resource: ResourceOut | None = None
    record: ResourceRecordOut | None = None


class ResourceQueryOut(BaseModel):
    resources: list[ResourceOut]
    records: list[ResourceRecordOut]
    next_cursor: int | None = None
    total_estimate: int = 0


class ArtifactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    plugin_id: int | None
    plugin_slug: str | None
    resource_record_id: int | None
    kind: str
    uri: str
    status: str
    name: str | None
    mime_type: str | None
    size_bytes: int | None
    superseded_by_artifact_id: int | None
    metadata_json: dict[str, Any] | None
    provenance_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class ResourceRepository(BaseRepository):
    """Read and write plugin-defined generic resource records."""

    def list_resources(
        self,
        *,
        plugin_slug: str | None = None,
        project_id: int | None = None,
    ) -> list[ResourceOut]:
        self._sync_catalog()
        rows = self._resource_rows(plugin_slug=plugin_slug)
        rows = self._filter_project_enabled(rows, project_id=project_id)
        return [self._resource_out(resource, plugin) for resource, plugin in rows]

    def get_resource(self, *, key: str, plugin_slug: str | None = None) -> ResourceOut:
        self._sync_catalog()
        resource, plugin = self._get_resource_pair(key=key, plugin_slug=plugin_slug)
        return self._resource_out(resource, plugin)

    def get_record(self, record_id: int) -> ResourceRecordOut:
        from stackos.repositories.project_access import require_project, user_principal

        self._sync_catalog()
        row = self._s.exec(
            select(ResourceRecord, Resource, Plugin)
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(col(ResourceRecord.id) == record_id)
        ).first()
        if row is None:
            raise NotFoundError(f"resource record {record_id} not found")
        record, resource, plugin = row
        if user_principal(self._target) is not None:
            require_project(self._target, record.project_id)
        return self._record_out(record, resource, plugin)

    def query_records(
        self,
        *,
        project_id: int,
        plugin_slug: str | None = None,
        resource_key: str | None = None,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[ResourceRecordOut]:
        self._sync_catalog()
        n = _normalise_limit(limit)
        filters: list[Any] = [col(ResourceRecord.project_id) == project_id]
        disabled_plugin_ids = self._disabled_plugin_ids(project_id)
        if disabled_plugin_ids:
            filters.append(col(Plugin.id).not_in(disabled_plugin_ids))
        if plugin_slug is not None:
            filters.append(col(Plugin.slug) == plugin_slug)
        if resource_key is not None:
            filters.append(col(Resource.key) == resource_key)

        count_stmt = (
            sa_select(func.count())
            .select_from(ResourceRecord)
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(*filters)
        )
        total = _scalar_count(self._s, count_stmt)

        stmt = (
            select(ResourceRecord, Resource, Plugin)
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(*filters)
        )
        if after_id is not None:
            stmt = stmt.where(col(ResourceRecord.id) > after_id)
        rows = list(self._s.exec(stmt.order_by(col(ResourceRecord.id).asc()).limit(n + 1)).all())
        page_rows = rows[:n]
        next_cursor = _required_id(page_rows[-1][0].id) if len(rows) > n and page_rows else None
        return Page(
            items=[
                self._record_out(record, resource, plugin) for record, resource, plugin in page_rows
            ],
            next_cursor=next_cursor,
            total_estimate=total,
        )

    def query(
        self,
        *,
        project_id: int | None = None,
        plugin_slug: str | None = None,
        resource_key: str | None = None,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> ResourceQueryOut:
        resources = self.list_resources(plugin_slug=plugin_slug, project_id=project_id)
        if resource_key is not None:
            resources = [resource for resource in resources if resource.key == resource_key]
        if project_id is None:
            return ResourceQueryOut(resources=resources, records=[], total_estimate=0)
        records = self.query_records(
            project_id=project_id,
            plugin_slug=plugin_slug,
            resource_key=resource_key,
            limit=limit,
            after_id=after_id,
        )
        return ResourceQueryOut(
            resources=resources,
            records=records.items,
            next_cursor=records.next_cursor,
            total_estimate=records.total_estimate,
        )

    def upsert_record(
        self,
        *,
        project_id: int,
        plugin_slug: str,
        resource_key: str,
        data_json: dict[str, Any],
        record_id: int | None = None,
        external_id: str | None = None,
        title: str | None = None,
        provenance_json: dict[str, Any] | None = None,
    ) -> Envelope[ResourceRecordOut]:
        self._sync_catalog()
        self._require_project(project_id, reserve=True)
        resource, plugin = self._get_resource_pair(key=resource_key, plugin_slug=plugin_slug)
        row = self._find_record(
            project_id=project_id,
            resource_id=_required_id(resource.id),
            record_id=record_id,
            external_id=external_id,
        )
        now = _utcnow()
        clean_data = redact_secrets(data_json)
        clean_provenance = redact_secrets(provenance_json) if provenance_json is not None else None
        self._validate_resource_data(resource=resource, plugin=plugin, data_json=clean_data)
        if row is None:
            row = ResourceRecord(
                project_id=project_id,
                resource_id=_required_id(resource.id),
                external_id=external_id,
                title=title,
                data_json=clean_data,
                provenance_json=clean_provenance,
            )
        else:
            row.external_id = external_id if external_id is not None else row.external_id
            row.title = title
            row.data_json = clean_data
            row.provenance_json = clean_provenance
            row.updated_at = now
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        return Envelope(
            data=self._record_out(row, resource, plugin),
            project_id=project_id,
        )

    def _validate_resource_data(
        self,
        *,
        resource: Resource,
        plugin: Plugin,
        data_json: dict[str, Any],
    ) -> None:
        schema = resource.schema_data or {}
        if not schema:
            return
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValidationError(
                "resource schema is invalid",
                data={
                    "plugin_slug": plugin.slug,
                    "resource_key": resource.key,
                    "next_operations": ["plugin validation", "resource.get"],
                },
            ) from exc
        validator = Draft202012Validator(schema)
        errors = sorted(
            validator.iter_errors(data_json),
            key=lambda item: (_resource_schema_error_paths(item)[0], str(item.validator)),
        )
        if not errors:
            return
        issues: list[dict[str, str]] = []
        for error in errors:
            for path in _resource_schema_error_paths(error):
                issues.append(
                    {
                        "path": path,
                        "code": f"schema_{error.validator or 'validation'}",
                        "message": _resource_schema_error_message(error),
                    }
                )
                if len(issues) >= 20:
                    break
            if len(issues) >= 20:
                break
        raise ValidationError(
            "resource data does not satisfy its declared schema",
            data={
                "plugin_slug": plugin.slug,
                "resource_key": resource.key,
                "issues": issues,
                "next_operations": ["resource.get"],
            },
        )

    def _find_record(
        self,
        *,
        project_id: int,
        resource_id: int,
        record_id: int | None,
        external_id: str | None,
    ) -> ResourceRecord | None:
        if record_id is not None:
            row = self._s.get(ResourceRecord, record_id)
            if row is None:
                raise NotFoundError(f"resource record {record_id} not found")
            if row.project_id != project_id or row.resource_id != resource_id:
                raise ConflictError(
                    "resource record does not match requested project/resource",
                    data={
                        "record_id": record_id,
                        "project_id": project_id,
                        "resource_id": resource_id,
                    },
                )
            return row
        if external_id is None:
            return None
        return self._s.exec(
            select(ResourceRecord).where(
                ResourceRecord.project_id == project_id,
                ResourceRecord.resource_id == resource_id,
                ResourceRecord.external_id == external_id,
            )
        ).first()

    def _resource_rows(self, *, plugin_slug: str | None = None) -> list[tuple[Resource, Plugin]]:
        stmt = select(Resource, Plugin).join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
        if plugin_slug is not None:
            stmt = stmt.where(col(Plugin.slug) == plugin_slug)
        rows = list(self._s.exec(stmt.order_by(col(Resource.key).asc())).all())
        rows.sort(key=lambda row: (*plugin_sort_key(row[1].slug, row[1].manifest_json), row[0].key))
        return rows

    def _get_resource_pair(
        self,
        *,
        key: str,
        plugin_slug: str | None = None,
    ) -> tuple[Resource, Plugin]:
        rows = [
            (resource, plugin)
            for resource, plugin in self._resource_rows(plugin_slug=plugin_slug)
            if resource.key == key
        ]
        if not rows:
            raise NotFoundError(f"resource {key!r} not found")
        if len(rows) > 1 and plugin_slug is None:
            raise ConflictError(
                "resource key is ambiguous; pass plugin_slug",
                data={"key": key, "plugin_slugs": sorted(plugin.slug for _, plugin in rows)},
            )
        return rows[0]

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

    def _record_out(
        self,
        row: ResourceRecord,
        resource: Resource,
        plugin: Plugin,
    ) -> ResourceRecordOut:
        assert row.id is not None and row.resource_id is not None
        return ResourceRecordOut(
            id=row.id,
            project_id=row.project_id,
            resource_id=row.resource_id,
            plugin_slug=plugin.slug,
            resource_key=resource.key,
            external_id=row.external_id,
            title=row.title,
            data_json=redact_secrets(row.data_json),
            provenance_json=redact_secrets(row.provenance_json)
            if row.provenance_json is not None
            else None,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _require_project(self, project_id: int, *, reserve: bool = False) -> None:
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(self._target).require_available(project_id, reserve=reserve)

    def _sync_catalog(self) -> None:
        from stackos.repositories.plugins import PluginRepository

        PluginRepository(self._target).sync_builtin_plugins()

    def _disabled_plugin_ids(self, project_id: int | None) -> set[int]:
        if project_id is None:
            return set()
        from stackos.repositories.project_access import require_project

        require_project(self._target, project_id)
        return {
            row.plugin_id
            for row in self._s.exec(
                select(ProjectPlugin).where(
                    col(ProjectPlugin.project_id) == project_id,
                    col(ProjectPlugin.enabled).is_(False),
                )
            ).all()
        }

    def find_record_by_external_id(
        self,
        *,
        project_id: int,
        plugin_slug: str,
        resource_key: str,
        external_id: str,
    ) -> ResourceRecord | None:
        """Resolve one plugin resource record by external id within an authorized project."""
        from stackos.repositories.project_access import require_project

        require_project(self._target, project_id)
        self._sync_catalog()
        return self._s.exec(
            select(ResourceRecord)
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(
                col(ResourceRecord.project_id) == project_id,
                col(ResourceRecord.external_id) == external_id,
                col(Resource.key) == resource_key,
                col(Plugin.slug) == plugin_slug,
            )
        ).first()

    def patch_record_data_by_external_id(
        self,
        *,
        project_id: int,
        plugin_slug: str,
        resource_key: str,
        external_id: str,
        patch_json: dict[str, Any],
    ) -> bool:
        """Merge redacted JSON fields onto one existing plugin resource record."""
        record = self.find_record_by_external_id(
            project_id=project_id,
            plugin_slug=plugin_slug,
            resource_key=resource_key,
            external_id=external_id,
        )
        if record is None:
            return False
        record.data_json = {
            **dict(record.data_json or {}),
            **redact_secrets(patch_json),
        }
        self._s.add(record)
        self._s.commit()
        return True

    def list_plugin_resource_records(
        self,
        *,
        plugin_slug: str,
        resource_key: str,
        project_id: int | None = None,
    ) -> list[ResourceRecord]:
        """List plugin resource records scoped to the caller's tenant/project boundary."""
        from stackos.repositories.project_access import project_owner_filter, require_project

        if project_id is not None:
            require_project(self._target, project_id)
        stmt = (
            select(ResourceRecord)
            .join(Project, col(ResourceRecord.project_id) == col(Project.id))
            .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
            .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
            .where(
                project_owner_filter(self._target),
                col(Resource.key) == resource_key,
                col(Plugin.slug) == plugin_slug,
            )
        )
        if project_id is not None:
            stmt = stmt.where(col(ResourceRecord.project_id) == project_id)
        return list(self._s.exec(stmt).all())

    def _filter_project_enabled(
        self,
        rows: list[tuple[Resource, Plugin]],
        *,
        project_id: int | None,
    ) -> list[tuple[Resource, Plugin]]:
        disabled_plugin_ids = self._disabled_plugin_ids(project_id)
        if not disabled_plugin_ids:
            return rows
        return [
            (resource, plugin) for resource, plugin in rows if plugin.id not in disabled_plugin_ids
        ]


class ArtifactRepository(BaseRepository):
    """Read and write generic artifact references."""

    def create_generated_file(
        self,
        *,
        asset_root: Path,
        path: Path,
        project_id: int,
        commit: bool = True,
        **artifact: Any,
    ) -> Envelope[ArtifactOut]:
        """Producer-only custody for one regular file, never inferred from provenance.

        Public artifact create/update keep their existing metadata-only contract.
        A custom output root is recorded as such; cleanup never treats it as the
        daemon's managed root. This record is immutable through artifact tools.
        """
        custody = self._generated_file_custody(
            asset_root=asset_root, path=path, project_id=project_id, uri=artifact.get("uri")
        )
        return self._create(
            project_id=project_id,
            _managed_file_json=custody,
            commit=commit,
            **artifact,
        )

    def create_uploaded_file(
        self,
        *,
        asset_root: Path,
        path: Path,
        project_id: int,
        kind: str,
        uri: str,
        size_bytes: int,
        sha256: str,
        request_sha256: str,
        plugin_slug: str | None = None,
        resource_record_id: int | None = None,
        status: str = "draft",
        name: str | None = None,
        mime_type: str | None = None,
        metadata_json: dict[str, Any] | None = None,
        provenance_json: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        run_id: int | None = None,
        authorize_in_tx: Callable[[], int | None] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically persist one uploaded artifact and optional fingerprint-verified receipt.

        Returns ``(response_payload, replayed)``. Callers must unlink ``path`` whenever
        ``replayed`` is ``True`` or this method raises.
        """
        max_int32 = 2**31 - 1
        if type(project_id) is not int or project_id <= 0 or project_id > max_int32:
            raise ValidationError("project_id must be a valid positive integer")
        if resource_record_id is not None and (
            type(resource_record_id) is not int
            or resource_record_id <= 0
            or resource_record_id > max_int32
        ):
            raise ValidationError("resource_record_id must be a valid positive integer")
        if run_id is not None and (type(run_id) is not int or run_id <= 0 or run_id > max_int32):
            raise ValidationError("run_id must be a valid positive integer")
        if not isinstance(kind, str) or not kind.strip() or len(kind) > 80:
            raise ValidationError("kind must be a non-empty string of at most 80 characters")
        if not isinstance(uri, str) or not uri or len(uri) > 2048:
            raise ValidationError("uri must be a non-empty string of at most 2048 characters")
        if name is not None and (not isinstance(name, str) or len(name) > 300):
            raise ValidationError("name must be at most 300 characters")
        from stackos.artifacts.files import (
            validate_upload_json_object,
            validate_upload_mime_type,
        )

        if mime_type is not None:
            mime_type = validate_upload_mime_type(mime_type)
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 120
        ):
            raise ValidationError(
                "idempotency_key must be a non-empty string of at most 120 characters"
            )
        if type(size_bytes) is not int or size_bytes < 0 or size_bytes > max_int32:
            raise ValidationError("size_bytes must be a valid non-negative integer")
        if metadata_json is not None:
            metadata_json = validate_upload_json_object(metadata_json, field="metadata_json")
            if "path" in metadata_json or "absolute_path" in metadata_json:
                raise ValidationError("metadata_json must not include path or absolute_path")
        if provenance_json is not None:
            provenance_json = validate_upload_json_object(provenance_json, field="provenance_json")
        status = self._validate_status(status)

        # Sync built-in catalog BEFORE opening the serialized upload transaction so
        # plugin upsert commits cannot split the atomic upload transaction.
        self._sync_catalog()
        if self._s.new or self._s.dirty or self._s.deleted:
            raise ValidationError("artifact upload requires a clean repository transaction")
        is_postgresql = self._s.connection().dialect.name == "postgresql"
        if not is_postgresql and self._s.in_transaction():
            self._s.rollback()

        from stackos.repositories.project_access import require_project
        from stackos.repositories.projects import ProjectRepository

        try:
            connection = self._s.connection()
            if not is_postgresql:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            self._s.expire_all()
            ProjectRepository(self._target).require_available(project_id, reserve=True)
            require_project(self._target, project_id)
            if authorize_in_tx is not None:
                run_id = authorize_in_tx()
            if resource_record_id is not None:
                record = self._s.get(ResourceRecord, resource_record_id)
                if record is None or record.project_id != project_id:
                    raise NotFoundError("project or child not found")
            idempotency_repo = None
            if idempotency_key is not None:
                from stackos.repositories.base import IdempotencyReplayError
                from stackos.repositories.runs import IdempotencyKeyRepository

                idempotency_repo = IdempotencyKeyRepository(self._target)
                try:
                    idempotency_repo.check_or_create(
                        project_id=project_id,
                        tool_name="artifact.upload",
                        idempotency_key=idempotency_key,
                        run_id=run_id,
                        request_digest=request_sha256,
                        commit=False,
                    )
                except IdempotencyReplayError as exc:
                    saved = exc.data.get("response_json")
                    if not isinstance(saved, dict) or not isinstance(saved.get("data"), dict):
                        raise ConflictError(
                            "idempotency key is already in use",
                            data={"project_id": project_id, "idempotency_key": idempotency_key},
                        ) from exc
                    if saved["data"].get("request_sha256") != request_sha256:
                        raise ConflictError(
                            "idempotency key belongs to a different file upload",
                            data={"project_id": project_id, "idempotency_key": idempotency_key},
                        ) from exc
                    replay = deepcopy(saved)
                    replay["data"]["replayed"] = True
                    self._s.commit()
                    return replay, True
            env = self.create_generated_file(
                asset_root=asset_root,
                path=path,
                project_id=project_id,
                commit=False,
                kind=kind,
                uri=uri,
                plugin_slug=plugin_slug,
                resource_record_id=resource_record_id,
                status=status,
                name=name,
                mime_type=mime_type,
                size_bytes=size_bytes,
                metadata_json=metadata_json,
                provenance_json=provenance_json,
            )
            artifact = env.data
            payload: dict[str, Any] = {
                "data": {
                    "artifact": artifact.model_dump(mode="json"),
                    "artifact_id": artifact.id,
                    "project_id": project_id,
                    "uri": artifact.uri,
                    "download_uri": f"/api/v1/projects/{project_id}/files/artifact/{artifact.id}",
                    "filename": path.name,
                    "content_type": artifact.mime_type or "application/octet-stream",
                    "bytes": size_bytes,
                    "sha256": sha256,
                    "idempotency_key": idempotency_key,
                    "request_sha256": request_sha256,
                    "replayed": False,
                },
                "run_id": run_id,
                "project_id": project_id,
            }
            if idempotency_key is not None and idempotency_repo is not None:
                idempotency_repo.update_response(
                    project_id=project_id,
                    tool_name="artifact.upload",
                    idempotency_key=idempotency_key,
                    response_json=payload,
                    request_digest=request_sha256,
                    commit=False,
                )
            self._s.commit()
            return payload, False
        except Exception:
            self._s.rollback()
            raise

    @staticmethod
    def _generated_file_custody(
        *, asset_root: Path, path: Path, project_id: int, uri: str | None
    ) -> dict[str, Any]:
        root = asset_root.resolve()
        if path.is_symlink() or path.resolve() != path.absolute():
            raise ValidationError("generated file must not use filesystem aliases")
        relative = path.relative_to(root)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValidationError("generated artifact must identify one regular file")
        if uri != "/generated-assets/" + relative.as_posix():
            raise ValidationError("generated artifact URI must identify its actual file")
        parts = relative.parts
        if parts[0] == "projects" and (len(parts) < 3 or parts[1] != str(project_id)):
            raise ValidationError("generated project file belongs to another project root")
        if parts[0] in {"action-outputs", "imap-transfers", "stripe-invoice-transfers"} and (
            len(parts) < 3 or parts[1] != f"project-{project_id}"
        ):
            raise ValidationError("generated file belongs to another project root")
        if parts[0] == "telegram" and (len(parts) < 3 or parts[1] != str(project_id)):
            raise ValidationError("generated Telegram file belongs to another project root")
        return {
            "root": str(root),
            "path": relative.as_posix(),
            "device": info.st_dev,
            "inode": info.st_ino,
        }

    def recover_generated_file_custody(
        self,
        *,
        project_id: int,
        artifact_id: int,
        uri: str,
        asset_root: Path,
        action_call_id: int,
        completed_at: datetime,
    ) -> None:
        """Accept normalized facts from the trusted action ledger, never public metadata.

        The action owner verifies success and interprets its receipt. This owner
        correlates the artifact and validates the actual leaf before storing custody.
        The caller's cleanup transaction commits recovery before removing receipts.
        """
        artifact = self._s.get(Artifact, artifact_id)
        if (
            artifact is None
            or artifact.project_id != project_id
            or artifact.managed_file_json is not None
            or artifact.uri != uri
            or artifact.created_at > completed_at
            or not uri.startswith("/generated-assets/")
        ):
            return
        relative = Path(uri.removeprefix("/generated-assets/"))
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            return
        try:
            custody = self._generated_file_custody(
                asset_root=asset_root, path=asset_root / relative, project_id=project_id, uri=uri
            )
        except (ValueError, OSError, ValidationError):
            return
        custody["evidence"] = {"basis": "action-audit", "action_call_id": action_call_id}
        artifact.managed_file_json = custody
        self._s.add(artifact)

    def reconcile_generated_file(
        self,
        *,
        project_id: int,
        project_slug: str,
        artifact_id: int,
        expected_uri: str,
        expected_sha256: str,
        confirm_ownership: bool,
        asset_root: Path,
    ) -> Envelope[ArtifactOut]:
        """Internal local-admin reconciliation for an unaudited legacy file.

        The admin-only project.reconcileFileOwnership operation publishes this
        method. A trusted REST handler context and an exact operator decision
        are required; ordinary artifact metadata cannot
        establish custody. It remains available for an incomplete cleanup.
        """
        from stackos.mcp.context import current_context
        from stackos.repositories.projects import ProjectRepository

        ctx = current_context()
        if (
            ctx is None
            or ctx.session is not self._s
            or ctx.project_id != project_id
            or ctx.extras.get("surface") != "rest"
            or ctx.extras.get("trusted_local_admin") is not True
            or ctx.extras.get("auth_scope") != "daemon-admin"
        ):
            raise ConflictError("legacy file reconciliation requires trusted local-admin authority")
        # Reserve the same project row as cleanup/admission before inspecting
        # its state. Reconciliation is allowed only after cleanup has stopped
        # for this exact ownership gap, never during its filesystem phase.
        self._s.exec(update(Project).where(col(Project.id) == project_id).values(id=Project.id))
        project = ProjectRepository(self._target).get(project_id)
        cleanup = project.cleanup_json or {}
        if (
            cleanup.get("status") != "incomplete"
            or cleanup.get("error_code") != "ProjectFileOwnershipRequired"
            or artifact_id not in cleanup.get("ownership_required_artifact_ids", [])
        ):
            raise ConflictError("artifact has no stopped cleanup ownership gap to reconcile")
        row = self._artifact_row(artifact_id, project_id=project_id)
        if (
            confirm_ownership is not True
            or project.slug != project_slug
            or row.uri != expected_uri
            or not expected_uri.startswith("/generated-assets/")
        ):
            raise ValidationError("exact project and artifact ownership confirmation is required")
        if row.managed_file_json is not None:
            raise ConflictError("artifact already has verified file custody")
        root = asset_root.resolve()
        path = root / expected_uri.removeprefix("/generated-assets/")
        custody = self._generated_file_custody(
            asset_root=root, path=path, project_id=project_id, uri=expected_uri
        )
        digest = hashlib.sha256()
        with ExitStack() as opened:
            parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            opened.callback(os.close, parent)
            for part in path.relative_to(root).parts[:-1]:
                parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                opened.callback(os.close, parent)
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino) != (custody["device"], custody["inode"]):
                    raise ConflictError("legacy file identity changed")
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ) or digest.hexdigest() != expected_sha256:
            raise ConflictError("legacy file does not match the reviewed content hash")
        custody["evidence"] = {
            "basis": "local-admin-reconciliation",
            "request_id": ctx.request_id,
            "sha256": expected_sha256,
        }
        row.managed_file_json = custody
        self._s.add(row)
        self._s.commit()
        return Envelope(data=self.get(artifact_id), project_id=project_id)

    def create(
        self,
        *,
        kind: str,
        uri: str,
        project_id: int | None = None,
        plugin_slug: str | None = None,
        resource_record_id: int | None = None,
        status: str = "draft",
        name: str | None = None,
        mime_type: str | None = None,
        size_bytes: int | None = None,
        metadata_json: dict[str, Any] | None = None,
        provenance_json: dict[str, Any] | None = None,
    ) -> Envelope[ArtifactOut]:
        return self._create(
            kind=kind,
            uri=uri,
            project_id=project_id,
            plugin_slug=plugin_slug,
            resource_record_id=resource_record_id,
            status=status,
            name=name,
            mime_type=mime_type,
            size_bytes=size_bytes,
            metadata_json=metadata_json,
            provenance_json=provenance_json,
        )

    def _create(
        self,
        *,
        kind: str,
        uri: str,
        project_id: int | None = None,
        plugin_slug: str | None = None,
        resource_record_id: int | None = None,
        status: str = "draft",
        name: str | None = None,
        mime_type: str | None = None,
        size_bytes: int | None = None,
        metadata_json: dict[str, Any] | None = None,
        provenance_json: dict[str, Any] | None = None,
        _managed_file_json: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> Envelope[ArtifactOut]:
        if commit:
            self._sync_catalog()
        if not kind:
            raise ValidationError("kind is required")
        if not uri:
            raise ValidationError("uri is required")
        status = self._validate_status(status)
        if project_id is not None:
            self._require_project(project_id, reserve=True)
        plugin = self._plugin_row(plugin_slug) if plugin_slug is not None else None
        record = self._s.get(ResourceRecord, resource_record_id) if resource_record_id else None
        if resource_record_id is not None and record is None:
            raise NotFoundError(f"resource record {resource_record_id} not found")
        if record is not None:
            if project_id is None:
                project_id = record.project_id
                self._require_project(project_id, reserve=True)
            elif record.project_id != project_id:
                raise ConflictError(
                    "artifact project does not match resource record project",
                    data={"project_id": project_id, "resource_record_id": resource_record_id},
                )
        from stackos.repositories.project_access import require_project, user_principal

        if user_principal(self._target) is not None:
            require_project(self._target, project_id)
        row = Artifact(
            project_id=project_id,
            plugin_id=plugin.id if plugin is not None else None,
            resource_record_id=resource_record_id,
            kind=kind,
            uri=uri,
            status=status,
            name=name,
            mime_type=mime_type,
            size_bytes=size_bytes,
            metadata_json=redact_secrets(metadata_json) if metadata_json is not None else None,
            provenance_json=(
                redact_secrets(provenance_json) if provenance_json is not None else None
            ),
            managed_file_json=_managed_file_json,
        )
        self._s.add(row)
        if commit:
            self._s.commit()
            self._s.refresh(row)
        else:
            self._s.flush()
        return Envelope(data=self._artifact_out(row, plugin), project_id=project_id)

    def update(
        self,
        artifact_id: int,
        *,
        project_id: int | None = None,
        fields: set[str] | None = None,
        kind: str | None = None,
        uri: str | None = None,
        plugin_slug: str | None = None,
        resource_record_id: int | None = None,
        status: str | None = None,
        name: str | None = None,
        mime_type: str | None = None,
        size_bytes: int | None = None,
        metadata_json: dict[str, Any] | None = None,
        metadata_patch_json: dict[str, Any] | None = None,
        provenance_json: dict[str, Any] | None = None,
        provenance_patch_json: dict[str, Any] | None = None,
        superseded_by_artifact_id: int | None = None,
    ) -> Envelope[ArtifactOut]:
        self._sync_catalog()
        row = self._artifact_row(artifact_id, project_id=project_id)
        requested = fields or set()
        self._assert_durable_artifact_mutable(row, requested=requested, status=status)
        plugin = self._s.get(Plugin, row.plugin_id) if row.plugin_id is not None else None
        if "plugin_slug" in requested:
            plugin = self._plugin_row(plugin_slug) if plugin_slug is not None else None
            row.plugin_id = plugin.id if plugin is not None else None
        if "resource_record_id" in requested:
            self._set_resource_record(row, resource_record_id)
        if "kind" in requested:
            if not kind:
                raise ValidationError("kind cannot be empty")
            row.kind = kind
        if "uri" in requested:
            if not uri:
                raise ValidationError("uri cannot be empty")
            row.uri = uri
        if "status" in requested:
            if status is None:
                raise ValidationError("status cannot be null")
            row.status = self._validate_status(status)
        if "name" in requested:
            row.name = name
        if "mime_type" in requested:
            row.mime_type = mime_type
        if "size_bytes" in requested:
            row.size_bytes = size_bytes
        if "metadata_json" in requested:
            row.metadata_json = redact_secrets(metadata_json) if metadata_json is not None else None
        if "metadata_patch_json" in requested and metadata_patch_json is not None:
            row.metadata_json = self._merge_json(row.metadata_json, metadata_patch_json)
        if "provenance_json" in requested:
            row.provenance_json = (
                redact_secrets(provenance_json) if provenance_json is not None else None
            )
        if "provenance_patch_json" in requested and provenance_patch_json is not None:
            row.provenance_json = self._merge_json(row.provenance_json, provenance_patch_json)
        if "superseded_by_artifact_id" in requested:
            row.superseded_by_artifact_id = superseded_by_artifact_id
        row.updated_at = _utcnow()
        self._s.add(row)
        self._s.commit()
        self._s.refresh(row)
        plugin = self._s.get(Plugin, row.plugin_id) if row.plugin_id is not None else None
        return Envelope(data=self._artifact_out(row, plugin), project_id=row.project_id)

    def archive(
        self,
        artifact_id: int,
        *,
        project_id: int | None = None,
        reason: str | None = None,
        metadata_patch_json: dict[str, Any] | None = None,
    ) -> Envelope[ArtifactOut]:
        lifecycle_patch = {
            "lifecycle": {
                "archived_at": _utcnow().isoformat(),
                **({"archive_reason": reason} if reason else {}),
            }
        }
        merged_patch = self._merge_json(lifecycle_patch, metadata_patch_json or {})
        return self.update(
            artifact_id,
            project_id=project_id,
            fields={"status", "metadata_patch_json"},
            status="archived",
            metadata_patch_json=merged_patch,
        )

    def supersede(
        self,
        artifact_id: int,
        *,
        replacement_artifact_id: int,
        project_id: int | None = None,
        reason: str | None = None,
        metadata_patch_json: dict[str, Any] | None = None,
    ) -> Envelope[ArtifactOut]:
        row = self._artifact_row(artifact_id, project_id=project_id)
        replacement = self._artifact_row(replacement_artifact_id, project_id=project_id)
        if row.id == replacement.id:
            raise ValidationError("replacement_artifact_id must differ from artifact_id")
        if (
            row.project_id is not None
            and replacement.project_id is not None
            and row.project_id != replacement.project_id
        ):
            raise ConflictError(
                "superseding artifact must belong to the same project",
                data={
                    "artifact_id": artifact_id,
                    "replacement_artifact_id": replacement_artifact_id,
                },
            )
        lifecycle_patch = {
            "lifecycle": {
                "superseded_at": _utcnow().isoformat(),
                "replacement_artifact_id": replacement_artifact_id,
                **({"supersede_reason": reason} if reason else {}),
            }
        }
        merged_patch = self._merge_json(lifecycle_patch, metadata_patch_json or {})
        return self.update(
            artifact_id,
            project_id=project_id,
            fields={"status", "superseded_by_artifact_id", "metadata_patch_json"},
            status="superseded",
            superseded_by_artifact_id=replacement_artifact_id,
            metadata_patch_json=merged_patch,
        )

    def get(self, artifact_id: int) -> ArtifactOut:
        self._sync_catalog()
        row = self._artifact_row(artifact_id)
        plugin = self._s.get(Plugin, row.plugin_id) if row.plugin_id is not None else None
        return self._artifact_out(row, plugin)

    def get_with_raw_metadata(
        self,
        artifact_id: int,
        *,
        project_id: int | None = None,
    ) -> tuple[ArtifactOut, dict[str, Any]]:
        """Fetch one artifact once, returning both sanitized output and raw metadata."""
        self._sync_catalog()
        row = self._artifact_row(artifact_id, project_id=project_id)
        plugin = self._s.get(Plugin, row.plugin_id) if row.plugin_id is not None else None
        return self._artifact_out(row, plugin), dict(row.metadata_json or {})

    def list_for_project_cleanup_scope(self, project_id: int) -> list[Artifact]:
        """List artifacts within the same tenant scope as ``project_id`` for cleanup."""
        from stackos.repositories.project_access import project_owner_filter, require_project

        project = require_project(self._target, project_id)
        if project.environment_id is not None or project.owner_user_id is not None:
            return list(
                self._s.exec(
                    select(Artifact)
                    .join(Project, col(Artifact.project_id) == col(Project.id))
                    .where(
                        project_owner_filter(self._target),
                        col(Project.environment_id) == project.environment_id,
                        col(Project.owner_user_id) == project.owner_user_id,
                    )
                ).all()
            )
        return list(
            self._s.exec(
                select(Artifact)
                .outerjoin(Project, col(Artifact.project_id) == col(Project.id))
                .where(
                    or_(
                        col(Artifact.project_id).is_(None),
                        (
                            col(Project.environment_id).is_(None)
                            & col(Project.owner_user_id).is_(None)
                        ),
                    )
                )
            ).all()
        )

    def list_surviving_durable_pins(self, project_id: int) -> list[DurableActionArtifact]:
        """List surviving durable artifact pins within the same tenant scope as ``project_id``."""
        from stackos.repositories.project_access import project_owner_filter, require_project

        project = require_project(self._target, project_id)
        stmt = (
            select(DurableActionArtifact)
            .join(DurableActionJob, col(DurableActionArtifact.job_id) == col(DurableActionJob.id))
            .join(Project, col(DurableActionJob.project_id) == col(Project.id))
            .where(
                project_owner_filter(self._target),
                col(DurableActionJob.project_id) != project_id,
            )
        )
        if project.environment_id is not None or project.owner_user_id is not None:
            stmt = stmt.where(
                col(Project.environment_id) == project.environment_id,
                col(Project.owner_user_id) == project.owner_user_id,
            )
        else:
            stmt = stmt.where(
                col(Project.environment_id).is_(None),
                col(Project.owner_user_id).is_(None),
            )
        return list(self._s.exec(stmt).all())

    def query(
        self,
        *,
        project_id: int | None = None,
        plugin_slug: str | None = None,
        resource_record_id: int | None = None,
        kind: str | None = None,
        status: str | None = None,
        include_inactive: bool = False,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[ArtifactOut]:
        self._sync_catalog()
        n = _normalise_limit(limit)
        filters: list[Any] = []
        from stackos.repositories.project_access import project_owner_filter, user_principal

        if user_principal(self._target) is not None:
            filters.append(
                col(Artifact.project_id).in_(
                    select(Project.id).where(project_owner_filter(self._target))
                )
            )
            if project_id is not None:
                self._require_project(project_id)
        if project_id is not None:
            filters.append(col(Artifact.project_id) == project_id)
        if resource_record_id is not None:
            filters.append(col(Artifact.resource_record_id) == resource_record_id)
        if kind is not None:
            filters.append(col(Artifact.kind) == kind)
        if status is not None:
            filters.append(col(Artifact.status) == self._validate_status(status))
        elif not include_inactive:
            filters.append(col(Artifact.status).in_(ARTIFACT_ACTIVE_STATUSES))
        if plugin_slug is not None:
            filters.append(col(Plugin.slug) == plugin_slug)

        count_stmt = (
            sa_select(func.count())
            .select_from(Artifact)
            .outerjoin(Plugin, col(Artifact.plugin_id) == col(Plugin.id))
            .where(*filters)
        )
        total = _scalar_count(self._s, count_stmt)

        stmt = select(Artifact, Plugin).outerjoin(Plugin, col(Artifact.plugin_id) == col(Plugin.id))
        if filters:
            stmt = stmt.where(*filters)
        if after_id is not None:
            stmt = stmt.where(col(Artifact.id) > after_id)
        rows = list(self._s.exec(stmt.order_by(col(Artifact.id).asc()).limit(n + 1)).all())
        page_rows = rows[:n]
        next_cursor = _required_id(page_rows[-1][0].id) if len(rows) > n and page_rows else None
        return Page(
            items=[self._artifact_out(artifact, plugin) for artifact, plugin in page_rows],
            next_cursor=next_cursor,
            total_estimate=total,
        )

    def _assert_durable_artifact_mutable(
        self,
        row: Artifact,
        *,
        requested: set[str],
        status: str | None,
    ) -> None:
        """Keep a sealed delivery's local source available through final receipt."""

        blocks_source = "uri" in requested or (
            "status" in requested and status is not None and status not in ARTIFACT_ACTIVE_STATUSES
        )
        if not blocks_source or row.id is None:
            return
        definite_terminal = [
            DurableActionItemStatus.SUCCEEDED,
            DurableActionItemStatus.FAILED,
            DurableActionItemStatus.CANCELLED,
        ]
        active_pin = self._s.exec(
            select(DurableActionArtifact.id)
            .join(
                DurableActionItem,
                col(DurableActionItem.job_id) == col(DurableActionArtifact.job_id),
            )
            .where(
                col(DurableActionArtifact.artifact_id) == row.id,
                ~col(DurableActionItem.state).in_(definite_terminal),
            )
            .limit(1)
        ).first()
        if active_pin is not None:
            raise ConflictError(
                "artifact is retained by a durable delivery awaiting final receipts",
                data={
                    "artifact_id": row.id,
                    "blocked_fields": sorted(requested & {"uri", "status"}),
                    "reason": "durable_delivery_active",
                },
            )

    def _artifact_out(self, row: Artifact, plugin: Plugin | None) -> ArtifactOut:
        assert row.id is not None
        from stackos.repositories.project_access import user_principal

        metadata = row.metadata_json
        if user_principal(self._target) is not None and metadata is not None:
            metadata = {k: v for k, v in metadata.items() if k not in {"path", "absolute_path"}}
        return ArtifactOut(
            id=row.id,
            project_id=row.project_id,
            plugin_id=row.plugin_id,
            plugin_slug=plugin.slug if plugin is not None else None,
            resource_record_id=row.resource_record_id,
            kind=row.kind,
            uri=row.uri,
            status=row.status,
            name=row.name,
            mime_type=row.mime_type,
            size_bytes=row.size_bytes,
            superseded_by_artifact_id=row.superseded_by_artifact_id,
            metadata_json=metadata,
            provenance_json=row.provenance_json,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _artifact_row(self, artifact_id: int, *, project_id: int | None = None) -> Artifact:
        from stackos.repositories.project_access import require_project, user_principal

        principal = user_principal(self._target)
        row = self._s.get(Artifact, artifact_id)
        if row is None:
            if principal is not None:
                raise NotFoundError("project or child not found")
            raise NotFoundError(f"artifact {artifact_id} not found")
        if project_id is not None and row.project_id != project_id:
            raise NotFoundError(
                f"artifact {artifact_id} not found in project {project_id}",
                data={"project_id": project_id, "artifact_id": artifact_id},
            )
        if principal is not None:
            require_project(self._target, row.project_id)
        return row

    def _set_resource_record(self, row: Artifact, resource_record_id: int | None) -> None:
        record = self._s.get(ResourceRecord, resource_record_id) if resource_record_id else None
        if resource_record_id is not None and record is None:
            raise NotFoundError(f"resource record {resource_record_id} not found")
        if record is None:
            row.resource_record_id = None
            return
        if row.project_id is None:
            row.project_id = record.project_id
        elif row.project_id != record.project_id:
            raise ConflictError(
                "artifact project does not match resource record project",
                data={
                    "project_id": row.project_id,
                    "resource_record_id": resource_record_id,
                },
            )
        row.resource_record_id = resource_record_id

    def _validate_status(self, status: str) -> str:
        normalized = status.strip().lower()
        if normalized not in ARTIFACT_STATUSES:
            raise ValidationError(
                "artifact status must be draft, approved, superseded, or archived",
                data={"status": status, "allowed": sorted(ARTIFACT_STATUSES)},
            )
        return normalized

    def _merge_json(
        self,
        base: dict[str, Any] | None,
        patch: dict[str, Any],
    ) -> dict[str, Any]:
        clean_patch = redact_secrets(patch)
        if base is None:
            return dict(clean_patch)
        merged = dict(base)
        for key, value in clean_patch.items():
            if isinstance(merged.get(key), dict) and isinstance(value, dict):
                merged[key] = self._merge_json(merged[key], value)
            else:
                merged[key] = value
        return merged

    def _plugin_row(self, plugin_slug: str) -> Plugin:
        row = self._s.exec(select(Plugin).where(Plugin.slug == plugin_slug)).first()
        if row is None:
            raise NotFoundError(f"plugin {plugin_slug!r} not found")
        return row

    def _require_project(self, project_id: int, *, reserve: bool = False) -> None:
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(self._target).require_available(project_id, reserve=reserve)

    def _sync_catalog(self) -> None:
        from stackos.repositories.plugins import PluginRepository

        PluginRepository(self._target).sync_builtin_plugins()


__all__ = [
    "ArtifactOut",
    "ArtifactRepository",
    "ResourceGetOut",
    "ResourceOut",
    "ResourceQueryOut",
    "ResourceRecordOut",
    "ResourceRepository",
]
