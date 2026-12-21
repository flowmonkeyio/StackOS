# mypy: disable-error-code=attr-defined
"""Bulk tracker ticket validation, preview, create, and update flows."""

from __future__ import annotations

from typing import (
    Any,
    Literal,
)

from sqlmodel import select

from stackos.db.models import (
    TaskTracker,
    TrackerTask,
    TrackerTicket,
    TrackerTicketDependency,
)
from stackos.repositories.base import (
    ConflictError,
    Envelope,
    NotFoundError,
    ValidationError,
)
from stackos.repositories.tracker.board import task_columns
from stackos.repositories.tracker.schema import (
    TrackerDependencyPreviewOut,
    TrackerListIssueOut,
    TrackerListItemResultOut,
    TrackerMutationOut,
)
from stackos.repositories.tracker.ticket_list_specs import (
    normalize_internal_dependency_declarations,
    normalize_ticket_key,
    normalize_ticket_spec,
    self_dependency_issue,
)
from stackos.repositories.tracker.utils import (
    DEPENDENCY_PATCH_FIELDS,
    TERMINAL_TRACKER_STATUSES,
    _required_id,
    _utcnow,
)


class TrackerBulkMixin:
    """Bulk tracker ticket validation, preview, create, and update flows."""

    def validate_ticket_list(
        self,
        *,
        project_id: int,
        ticket_list_json: dict[str, Any],
    ) -> TrackerMutationOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerMutationOut(
                tracker=self._empty_tracker_out(project_id=project_id),
                errors=[
                    TrackerListIssueOut(
                        field="task_key",
                        message="tracker task not found for list validation",
                    )
                ],
                valid=False,
                dry_run=True,
                rev=0,
            )
        task, specs, errors, warnings = self._prepare_ticket_list(tracker, ticket_list_json)
        # Apply checks this binding in _create_ticket_row and preserves the native
        # validation error. Previews report the same requirement on each ticket.
        if task is not None:
            for spec in specs:
                try:
                    self._validate_workflow_task_ticket_binding(
                        task=task,
                        key=spec["key"],
                        run_plan_id=spec["run_plan_id"],
                        run_plan_step_id=spec["run_plan_step_id"],
                    )
                except ValidationError as exc:
                    errors.append(
                        TrackerListIssueOut(
                            index=spec["index"],
                            key=spec["key"],
                            field="run_plan_id",
                            message=f"{exc}. Supply run_plan_id and step_id together.",
                        )
                    )
        return TrackerMutationOut(
            tracker=self._tracker_out(tracker),
            task=self._task_out(task) if task is not None else None,
            results=[
                TrackerListItemResultOut(index=spec["index"], action="validated", key=spec["key"])
                for spec in specs
            ],
            errors=errors,
            warnings=warnings,
            valid=not errors,
            dry_run=True,
            rev=tracker.rev,
        )

    def create_ticket_list(
        self,
        *,
        project_id: int,
        ticket_list_json: dict[str, Any],
        actor: str | None = None,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            out = TrackerMutationOut(
                tracker=self._empty_tracker_out(project_id=project_id),
                errors=[
                    TrackerListIssueOut(
                        field="task_key",
                        message="tracker task not found for list create",
                    )
                ],
                valid=False,
                rev=0,
            )
            return Envelope(data=out, project_id=project_id)
        task, specs, errors, warnings = self._prepare_ticket_list(tracker, ticket_list_json)
        if task is None or errors:
            out = TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task) if task is not None else None,
                results=[
                    TrackerListItemResultOut(index=spec["index"], action="error", key=spec["key"])
                    for spec in specs
                ],
                errors=errors,
                warnings=warnings,
                valid=False,
                rev=tracker.rev,
            )
            return Envelope(data=out, project_id=project_id)

        now = _utcnow()
        created: list[TrackerTicket] = []
        created_by_key: dict[str, TrackerTicket] = {}
        # One savepoint owns all skeletons, relations, revisions and task rollup.
        try:
            with self._s.begin_nested():
                old_column = task_columns(self._s, [task])[task.id]
                for spec in specs:
                    ticket = self._create_ticket_row(
                        tracker=tracker,
                        task=task,
                        key=spec["key"],
                        title=spec["title"],
                        goal=spec["goal"],
                        status=spec["status"],
                        kind=spec["kind"],
                        assignee=spec["assignee"],
                        priority_key=spec["priority_key"],
                        lane_key=spec["lane_key"],
                        blocker_reason=spec["blocker_reason"],
                        outcome=spec["outcome"],
                        effort=spec["effort"],
                        source_kind=spec["source_kind"],
                        source_json=spec["source_json"],
                        definition_of_done_json=spec["definition_of_done_json"],
                        constraints_json=spec["constraints_json"],
                        expected_changes_json=spec["expected_changes_json"],
                        allowed_paths_json=spec["allowed_paths_json"],
                        completion_evidence_json=spec["completion_evidence_json"],
                        context_json=spec["context_json"],
                        metadata_json=spec["metadata_json"],
                        run_plan_id=spec["run_plan_id"],
                        run_plan_step_id=spec["run_plan_step_id"],
                        created_by=spec["created_by"] or actor,
                        now=now,
                    )
                    created.append(ticket)
                    created_by_key[ticket.key] = ticket

                for spec in specs:
                    ticket = created_by_key[spec["key"]]
                    parent_key = spec["parent_ticket_key"]
                    if parent_key:
                        parent = created_by_key.get(parent_key) or self._ticket_by_key(
                            tracker.id, parent_key
                        )
                        ticket.parent_ticket_id = parent.id
                        self._s.add(ticket)
                    for dependency_key in spec["dependency_keys"]:
                        dependency = created_by_key.get(dependency_key) or self._ticket_by_key(
                            tracker.id, dependency_key
                        )
                        self._add_dependency(tracker, ticket, dependency)
                    for reference in spec["references_json"]:
                        self._add_reference(tracker, ticket, reference)
                    self._record_revision(
                        tracker,
                        actor=actor or spec["created_by"],
                        change_kind="list-create",
                        entity_kind="ticket",
                        entity_id=ticket.id,
                        entity_key=ticket.key,
                        summary=f"Created ticket {ticket.key} from list.",
                        after_json=self._ticket_snapshot(ticket),
                        patch_json={"lane_key": spec["lane_key"]}
                        if spec["status"] in TERMINAL_TRACKER_STATUSES
                        else None,
                        commit=False,
                    )

                self._sync_task_status(task, now=now, old_column=old_column)
        except Exception:
            # _record_revision marks these SQL-allocated values clean; a nested
            # rollback does not expire them automatically for retained callers.
            self._s.expire(tracker, ["rev", "updated_at"])
            raise
        self._s.commit()
        for ticket in created:
            self._s.refresh(ticket)
        out = TrackerMutationOut(
            tracker=self._tracker_out(tracker),
            task=self._task_out(task),
            tickets=self._ticket_out_many(created),
            dependencies=self._dependency_out_for_tickets(created),
            results=[
                TrackerListItemResultOut(
                    index=spec["index"],
                    action="created",
                    key=spec["key"],
                    id=created_by_key[spec["key"]].id,
                    ticket=self._ticket_out(created_by_key[spec["key"]]),
                )
                for spec in specs
            ],
            warnings=warnings,
            valid=True,
            rev=tracker.rev,
        )
        return Envelope(data=out, project_id=project_id)

    def update_ticket_list(
        self,
        *,
        project_id: int,
        updates_json: list[dict[str, Any]],
        actor: str | None = None,
        dry_run: bool = False,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            out = TrackerMutationOut(
                tracker=self._empty_tracker_out(project_id=project_id),
                errors=[TrackerListIssueOut(message="tracker not found for ticket list update")],
                valid=False,
                rev=0,
            )
            return Envelope(data=out, project_id=project_id)
        if not isinstance(updates_json, list):
            raise ValidationError("updates_json must be a list")
        if dry_run:
            return self._preview_ticket_list_update(
                project_id=project_id,
                tracker=tracker,
                updates_json=updates_json,
            )

        results: list[TrackerListItemResultOut] = []
        changed: list[TrackerTicket] = []
        for index, item in enumerate(updates_json):
            if not isinstance(item, dict):
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        error="update entries must be objects",
                    )
                )
                continue
            patch_json = item.get("patch_json", item.get("patch"))
            if not isinstance(patch_json, dict):
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                        error="update entry patch_json must be an object",
                    )
                )
                continue
            if not patch_json:
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="noop",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                    )
                )
                continue
            try:
                self._validate_ticket_patch_fields(patch_json)
                with self._s.begin_nested():
                    ticket = self._ticket_from_list_update(tracker.id, item)
                    task = self._s.get(TrackerTask, ticket.task_id)
                    if task is None:
                        raise NotFoundError(
                            "ticket task not found", data={"ticket_key": ticket.key}
                        )
                    before = self._ticket_snapshot(ticket)
                    old_column = task_columns(self._s, [task])[task.id]
                    old_status = ticket.status
                    self._apply_ticket_patch(tracker, ticket, patch_json)
                    self._record_tracker_ticket_status_event(
                        ticket,
                        old_status,
                        ticket.status,
                        task=task,
                        actor=actor,
                        reason="tracker.update_ticket_list",
                    )
                    self._sync_task_status(
                        task,
                        now=_utcnow(),
                        old_column=old_column,
                        lifecycle_changed=old_status != ticket.status,
                    )
                    self._record_revision(
                        tracker,
                        actor=actor,
                        change_kind="list-update",
                        entity_kind="ticket",
                        entity_id=ticket.id,
                        entity_key=ticket.key,
                        summary=f"Updated ticket {ticket.key} from list.",
                        before_json=before,
                        after_json=self._ticket_snapshot(ticket),
                        patch_json=patch_json,
                        commit=False,
                    )
                changed.append(ticket)
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="updated",
                        key=ticket.key,
                        id=ticket.id,
                        changed_fields=list(patch_json.keys()),
                        ticket=self._ticket_out(ticket),
                    )
                )
            except (ConflictError, NotFoundError, ValidationError, ValueError) as exc:
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                        error=str(exc),
                        error_data=getattr(exc, "data", None),
                    )
                )

        if changed:
            self._s.commit()
            for ticket in changed:
                self._s.refresh(ticket)
        errors = [
            TrackerListIssueOut(
                index=result.index,
                key=result.key,
                message=result.error or "ticket update failed",
            )
            for result in results
            if result.action == "error"
        ]
        out = TrackerMutationOut(
            tracker=self._tracker_out(tracker),
            tickets=self._ticket_out_many(changed),
            dependencies=self._dependency_out_for_tickets(changed),
            results=results,
            errors=errors,
            valid=not errors,
            rev=tracker.rev,
        )
        return Envelope(data=out, project_id=project_id)

    def _prepare_ticket_list(
        self,
        tracker: TaskTracker,
        ticket_list_json: dict[str, Any],
    ) -> tuple[TrackerTask | None, list[dict[str, Any]], list[TrackerListIssueOut], list[str]]:
        errors: list[TrackerListIssueOut] = []
        warnings: list[str] = []
        specs: list[dict[str, Any]] = []
        if not isinstance(ticket_list_json, dict):
            return (
                None,
                [],
                [TrackerListIssueOut(message="ticket_list_json must be an object")],
                warnings,
            )
        task_key = str(ticket_list_json.get("task_key") or "").strip()
        if not task_key:
            errors.append(TrackerListIssueOut(field="task_key", message="task_key is required"))
            return None, specs, errors, warnings
        task = self._task_by_key(tracker.id, task_key, missing_ok=True)
        if task is None:
            errors.append(
                TrackerListIssueOut(
                    field="task_key",
                    key=task_key,
                    message="tracker task not found",
                )
            )
            return None, specs, errors, warnings

        raw_tickets = ticket_list_json.get("tickets")
        if not isinstance(raw_tickets, list) or not raw_tickets:
            errors.append(
                TrackerListIssueOut(field="tickets", message="tickets must be a non-empty list")
            )
            return task, specs, errors, warnings

        seen_keys: set[str] = set()
        for index, raw in enumerate(raw_tickets):
            normalized_raw, key, key_errors = normalize_ticket_key(
                raw,
                index=index,
                seen_keys=seen_keys,
            )
            errors.extend(key_errors)
            if normalized_raw is None or key is None:
                continue
            seen_keys.add(key)
            if self._ticket_by_key(tracker.id, key, missing_ok=True) is not None:
                errors.append(
                    TrackerListIssueOut(
                        index=index,
                        key=key,
                        field="key",
                        message="tracker ticket key already exists",
                    )
                )
            spec, spec_errors, spec_warnings = normalize_ticket_spec(
                normalized_raw,
                index=index,
                key=key,
                list_created_by=ticket_list_json.get("created_by"),
            )
            errors.extend(spec_errors)
            warnings.extend(spec_warnings)
            specs.append(spec)

        by_key = {spec["key"]: spec for spec in specs}
        dependency_declarations, dependency_errors = normalize_internal_dependency_declarations(
            ticket_list_json.get("dependencies", []),
            list_ticket_keys=set(by_key),
        )
        errors.extend(dependency_errors)
        for ticket_key, dependency_key in dependency_declarations:
            target = by_key[ticket_key]
            if dependency_key not in target["dependency_keys"]:
                target["dependency_keys"].append(dependency_key)

        for spec in specs:
            if spec["parent_ticket_key"]:
                self._validate_ticket_list_ref(
                    tracker, spec["parent_ticket_key"], by_key, errors, spec, "parent_ticket_key"
                )
            for dependency_key in spec["dependency_keys"]:
                self._validate_ticket_list_ref(
                    tracker, dependency_key, by_key, errors, spec, "dependency_keys"
                )
            if (issue := self_dependency_issue(spec)) is not None:
                errors.append(issue)
            try:
                self._validate_delivery_scope(
                    tracker,
                    task.id,
                    spec["metadata_json"],
                    spec["status"],
                    spec["parent_ticket_key"],
                    new_parent_keys=set(by_key),
                    ticket_key=spec["key"],
                )
                self._validate_workflow_ticket_initial_status(
                    key=spec["key"],
                    status=spec["status"],
                    blocker_reason=spec["blocker_reason"],
                    run_plan_id=spec["run_plan_id"],
                    run_plan_step_id=spec["run_plan_step_id"],
                    allow_workflow_status_from_run_plan=False,
                )
            except ValidationError as exc:
                errors.append(
                    TrackerListIssueOut(
                        index=spec["index"],
                        key=spec["key"],
                        field=exc.data.get("field", "status"),
                        message=str(exc),
                    )
                )
        return task, specs, errors, warnings

    def _validate_ticket_list_ref(
        self,
        tracker: TaskTracker,
        ticket_key: str,
        list_specs: dict[str, dict[str, Any]],
        errors: list[TrackerListIssueOut],
        spec: dict[str, Any],
        field: str,
    ) -> None:
        if ticket_key in list_specs:
            return
        if self._ticket_by_key(tracker.id, ticket_key, missing_ok=True) is not None:
            return
        errors.append(
            TrackerListIssueOut(
                index=spec["index"],
                key=spec["key"],
                field=field,
                message=f"referenced ticket {ticket_key!r} does not exist",
            )
        )

    def _preview_ticket_list_update(
        self,
        *,
        project_id: int,
        tracker: TaskTracker,
        updates_json: list[dict[str, Any]],
    ) -> Envelope[TrackerMutationOut]:
        results: list[TrackerListItemResultOut] = []
        tickets: list[TrackerTicket] = []
        total_added = 0
        total_removed = 0
        projected_tickets: dict[int, TrackerTicket] = {}
        dependency_overrides: dict[int, dict[int, str]] = {}
        for index, item in enumerate(updates_json):
            if not isinstance(item, dict):
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        error="update entries must be objects",
                    )
                )
                continue
            patch_json = item.get("patch_json", item.get("patch"))
            if not isinstance(patch_json, dict):
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                        error="update entry patch_json must be an object",
                    )
                )
                continue
            if not patch_json:
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="noop",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                    )
                )
                continue
            try:
                saved = self._ticket_from_list_update(tracker.id, item)
                ticket_id = _required_id(saved.id, "ticket")
                ticket = projected_tickets.get(ticket_id, saved)
                dependency_preview = self._validate_ticket_patch(
                    tracker,
                    ticket,
                    patch_json,
                    dependency_overrides=dependency_overrides,
                    projected_tickets=projected_tickets,
                )
                # Only validation-relevant state is projected, on detached copies.
                # Later items see prior successes, just like per-item apply/savepoints.
                projected = TrackerTicket(**ticket.model_dump())
                self._project_ticket_patch(tracker, projected, patch_json)
                # Apply records the last declared lane in revisions before the
                # terminal display lane hides it. Preview has no new revisions.
                if projected.lane_key == "done":
                    projected.lane_key = ticket.lane_key
                if dependency_preview is not None:
                    # Capture edge types when the patch writes them. An unrelated
                    # later change in parentage cannot reclassify existing edges.
                    edges: dict[int, str] = {}
                    for key in dependency_preview.final_dependency_keys:
                        dependency = self._ticket_by_key(tracker.id, key)
                        dep_id = _required_id(dependency.id, "ticket")
                        edges[dep_id] = self._dependency_type(
                            projected, projected_tickets.get(dep_id, dependency)
                        )
                    dependency_overrides[ticket_id] = edges
                    total_added += len(dependency_preview.added_dependency_keys)
                    total_removed += len(dependency_preview.removed_dependency_keys)
                projected_tickets[ticket_id] = projected
                # A dry run reports saved snapshots alongside the proposed changes.
                tickets.append(saved)
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="validated",
                        key=ticket.key,
                        id=ticket.id,
                        changed_fields=list(patch_json.keys()),
                        dependency_preview=dependency_preview,
                        ticket=self._ticket_out(saved),
                    )
                )
            except (ConflictError, NotFoundError, ValidationError, ValueError) as exc:
                results.append(
                    TrackerListItemResultOut(
                        index=index,
                        action="error",
                        key=str(item.get("ticket_key") or "") or None,
                        id=item.get("ticket_id")
                        if isinstance(item.get("ticket_id"), int)
                        else None,
                        error=str(exc),
                        error_data=getattr(exc, "data", None),
                    )
                )

        errors = [
            TrackerListIssueOut(
                index=result.index,
                key=result.key,
                message=result.error or "ticket update preview failed",
            )
            for result in results
            if result.action == "error"
        ]
        warnings: list[str] = []
        if total_removed >= 3 and total_removed > max(total_added * 2, total_added + 2):
            warnings.append(
                "dependency preview removes "
                f"{total_removed} edges and adds {total_added}; review direction before applying"
            )
        out = TrackerMutationOut(
            tracker=self._tracker_out(tracker),
            tickets=self._ticket_out_many(tickets),
            results=results,
            errors=errors,
            warnings=warnings,
            valid=not errors,
            dry_run=True,
            rev=tracker.rev,
        )
        return Envelope(data=out, project_id=project_id)

    def _preview_dependency_patch(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
        *,
        dependency_overrides: dict[int, dict[int, str]] | None = None,
    ) -> TrackerDependencyPreviewOut | None:
        if not any(field in patch_json for field in DEPENDENCY_PATCH_FIELDS):
            return None
        if "dependency_keys" in patch_json and (
            "add_dependency_keys" in patch_json or "remove_dependency_keys" in patch_json
        ):
            raise ValidationError(
                "dependency_keys cannot be combined with add_dependency_keys or "
                "remove_dependency_keys"
            )

        current_rows = self._dependency_rows_for_ticket(ticket.id)
        current_ids = [
            row.depends_on_ticket_id for row in current_rows if row.depends_on_ticket_id is not None
        ]
        if dependency_overrides is not None and ticket.id in dependency_overrides:
            current_ids = list(dependency_overrides[ticket.id])
        current_keys = self._dependency_keys_from_ids(current_ids)
        final_ids = list(current_ids)
        requested_by_id: dict[int, str] = {
            dependency_id: dependency_key
            for dependency_id, dependency_key in zip(current_ids, current_keys, strict=False)
        }

        if "dependency_keys" in patch_json:
            mode: Literal["replace", "add-remove"] = "replace"
            final_ids = []
            for dependency_key in self._dependency_patch_keys(patch_json, "dependency_keys"):
                dependency = self._ticket_by_key(tracker.id, dependency_key)
                dependency_id = _required_id(dependency.id, "ticket")
                if dependency_id not in final_ids:
                    final_ids.append(dependency_id)
                requested_by_id[dependency_id] = dependency.key
        else:
            mode = "add-remove"
            for dependency_key in self._dependency_patch_keys(patch_json, "add_dependency_keys"):
                dependency = self._ticket_by_key(tracker.id, dependency_key)
                dependency_id = _required_id(dependency.id, "ticket")
                if dependency_id not in final_ids:
                    final_ids.append(dependency_id)
                requested_by_id[dependency_id] = dependency.key
            if patch_json.get("add_dependency_keys") and patch_json.get("remove_dependency_keys"):
                # Preserve the canonical add-before-remove checks: a later removal
                # cannot authorize adding a self edge or a cycle, even transiently.
                self._validate_dependency_preview_graph(
                    tracker, ticket, final_ids, dependency_overrides=dependency_overrides
                )
            for dependency_key in self._dependency_patch_keys(patch_json, "remove_dependency_keys"):
                dependency = self._ticket_by_key(tracker.id, dependency_key)
                dependency_id = _required_id(dependency.id, "ticket")
                if dependency_id not in final_ids:
                    raise ValidationError(
                        "ticket dependency edge does not exist",
                        data={"ticket_key": ticket.key, "depends_on": dependency.key},
                    )
                final_ids = [item for item in final_ids if item != dependency_id]
                requested_by_id[dependency_id] = dependency.key

        self._validate_dependency_preview_graph(
            tracker, ticket, final_ids, dependency_overrides=dependency_overrides
        )
        final_keys = [
            requested_by_id.get(dependency_id) or self._dependency_keys_from_ids([dependency_id])[0]
            for dependency_id in final_ids
        ]
        current_id_set = set(current_ids)
        final_id_set = set(final_ids)
        added_ids = [
            dependency_id for dependency_id in final_ids if dependency_id not in current_id_set
        ]
        removed_ids = [
            dependency_id for dependency_id in current_ids if dependency_id not in final_id_set
        ]
        kept_ids = [dependency_id for dependency_id in final_ids if dependency_id in current_id_set]
        warnings: list[str] = []
        if current_ids and not final_ids:
            warnings.append("dependency preview removes all existing dependency edges")
        if len(removed_ids) >= 3 and len(removed_ids) > max(len(added_ids) * 2, len(added_ids) + 2):
            warnings.append(
                "dependency preview removes "
                f"{len(removed_ids)} edges and adds {len(added_ids)}; review direction"
            )
        return TrackerDependencyPreviewOut(
            ticket_key=ticket.key,
            mode=mode,
            current_dependency_keys=current_keys,
            final_dependency_keys=final_keys,
            added_dependency_keys=[
                requested_by_id.get(dependency_id)
                or self._dependency_keys_from_ids([dependency_id])[0]
                for dependency_id in added_ids
            ],
            removed_dependency_keys=[
                requested_by_id.get(dependency_id)
                or self._dependency_keys_from_ids([dependency_id])[0]
                for dependency_id in removed_ids
            ],
            kept_dependency_keys=[
                requested_by_id.get(dependency_id)
                or self._dependency_keys_from_ids([dependency_id])[0]
                for dependency_id in kept_ids
            ],
            warnings=warnings,
        )

    def _dependency_patch_keys(self, patch_json: dict[str, Any], field: str) -> list[str]:
        if field not in patch_json:
            return []
        if not isinstance(patch_json[field], list):
            raise ValidationError(f"{field} must be a list")
        return list(dict.fromkeys(str(key) for key in patch_json[field]))

    def _dependency_keys_from_ids(self, dependency_ids: list[int]) -> list[str]:
        keys: list[str] = []
        for dependency_id in dependency_ids:
            dependency = self._s.get(TrackerTicket, dependency_id)
            if dependency is not None:
                keys.append(dependency.key)
        return keys

    def _validate_dependency_preview_graph(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        final_dependency_ids: list[int],
        *,
        dependency_overrides: dict[int, dict[int, str]] | None = None,
    ) -> None:
        ticket_id = _required_id(ticket.id, "ticket")
        if ticket_id in final_dependency_ids:
            raise ValidationError("ticket cannot depend on itself", data={"ticket_key": ticket.key})
        rows = list(
            self._s.exec(
                select(TrackerTicketDependency).where(
                    TrackerTicketDependency.tracker_id == tracker.id
                )
            )
        )
        adjacency: dict[int, set[int]] = {}
        for row in rows:
            row_ticket_id = row.ticket_id
            depends_on_id = row.depends_on_ticket_id
            if row_ticket_id is None or depends_on_id is None or row_ticket_id == ticket_id:
                continue
            adjacency.setdefault(row_ticket_id, set()).add(depends_on_id)
        for projected_id, dependencies in (dependency_overrides or {}).items():
            adjacency[projected_id] = set(dependencies)
        adjacency[ticket_id] = set(final_dependency_ids)
        for dependency_id in final_dependency_ids:
            if self._dependency_graph_reaches(adjacency, dependency_id, ticket_id):
                dependency_key = self._dependency_keys_from_ids([dependency_id])[0]
                raise ConflictError(
                    "ticket dependency would create a cycle",
                    data={"ticket_key": ticket.key, "depends_on": dependency_key},
                )

    def _dependency_graph_reaches(
        self,
        adjacency: dict[int, set[int]],
        start_id: int,
        target_id: int,
    ) -> bool:
        stack = [start_id]
        seen: set[int] = set()
        while stack:
            current = stack.pop()
            if current == target_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            stack.extend(adjacency.get(current, set()))
        return False

    def _ticket_from_list_update(
        self,
        tracker_id: int | None,
        item: dict[str, Any],
    ) -> TrackerTicket:
        if isinstance(item.get("ticket_id"), int):
            ticket = self._s.get(TrackerTicket, item["ticket_id"])
            if ticket is not None and ticket.tracker_id == tracker_id:
                return ticket
            raise NotFoundError("tracker ticket not found", data={"ticket_id": item["ticket_id"]})
        return self._ticket_by_key(tracker_id, str(item.get("ticket_key") or ""))


__all__ = [
    "TrackerBulkMixin",
]
