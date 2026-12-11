"""Minimal installation fence, read under the caller's SQLite writer boundary."""

from typing import Any

from sqlmodel import Session, select

from stackos.db.models import ManagedUpgrade, TrackerTask
from stackos.execution_context import ExecutionContext
from stackos.repositories.base import BaseRepository, ConflictError, NotFoundError
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES


class ManagedUpgradeRepository(BaseRepository):
    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        super().__init__(session_or_ctx)

    def active(self) -> ManagedUpgrade | None:
        return self.session.exec(select(ManagedUpgrade).where(ManagedUpgrade.active == 1)).first()

    def require_unfenced(self) -> None:
        if row := self.active():
            raise ConflictError(
                "Managed upgrade has fenced admission and dispatch",
                data={
                    "code": "managed_upgrade_fenced",
                    "upgrade_id": row.upgrade_id,
                    "revision": row.revision,
                    "status": row.status,
                    "next_operations": ["maintenance.upgradeStatus"],
                },
            )

    def status(
        self, upgrade_id: str | None = None, *, daemon_generation: str | None = None
    ) -> dict[str, Any]:
        row = self.session.get(ManagedUpgrade, upgrade_id) if upgrade_id else self.active()
        if row is None:
            if upgrade_id:
                raise NotFoundError("Managed upgrade not found", data={"upgrade_id": upgrade_id})
            return {"status": "idle", "revision": 0, "checkpoint_refs": []}
        checkpoints = [self._checkpoint(ref, row.upgrade_id) for ref in row.checkpoint_refs_json]
        return {
            "upgrade_id": row.upgrade_id,
            "source_identity": row.source_identity,
            "target_identity": row.target_identity,
            "revision": row.revision,
            "status": row.status,
            "fenced": row.active == 1,
            "postflight": row.postflight_json,
            "checkpoint_refs": row.checkpoint_refs_json,
            "checkpoints": checkpoints,
            "recovery_required": any(
                item["status"] in {"held", "unavailable"}
                or (
                    item["status"] == "consumed"
                    and (
                        item["continuation_state"] == "unconfirmed"
                        or item.get("issues")
                        or (
                            item["continuation_state"] in {"pending", "dispatched"}
                            and daemon_generation is not None
                            and item["continuation_generation"] != daemon_generation
                        )
                    )
                )
                for item in checkpoints
            ),
        }

    def _checkpoint(self, ref: dict[str, Any], upgrade_id: str) -> dict[str, Any]:
        task = self.session.get(TrackerTask, ref["task_id"])
        state = (task.metadata_json or {}).get("delivery", {}) if task else {}
        checkpoint = next(
            (
                item
                for item in [
                    state.get("upgrade_checkpoint", {}),
                    *state.get("upgrade_checkpoint_history", []),
                ]
                if isinstance(item, dict)
                and item.get("handoff_id") == ref["handoff_id"]
                and item.get("upgrade_id") == upgrade_id
            ),
            {},
        )
        if checkpoint.get("handoff_id") != ref["handoff_id"]:
            return {**ref, "status": "unavailable", "issues": ["checkpoint_identity_changed"]}
        continuation = {}
        issues = checkpoint.get("issues")
        if checkpoint.get("status") == "consumed":
            dispatched = checkpoint.get("continuation_dispatch_started")
            cursor = state.get("upgrade_continuation") or {}
            stopped = state.get("handoff_id") == checkpoint.get("continuation_handoff_id") and (
                state.get("status") == "stopped"
            )
            if stopped and not issues:
                issues = ["Continuation stopped; reconcile the original delivery owner"]
            settled = (
                dispatched is True
                and bool(checkpoint.get("continuation_settled_handoff_id"))
                and checkpoint["continuation_settled_handoff_id"]
                == checkpoint.get("continuation_handoff_id")
            ) or (
                state.get("handoff_id") == checkpoint.get("continuation_handoff_id")
                and (
                    (task is not None and task.status in TERMINAL_TRACKER_STATUSES)
                    or (dispatched is True and cursor.get("handoff_id") != state.get("handoff_id"))
                )
            )
            continuation = {
                "continuation_state": "settled"
                if settled
                else "unconfirmed"
                if stopped
                else "dispatched"
                if dispatched is True
                else "pending"
                if dispatched is False
                else "unconfirmed",
                "continuation_generation": (checkpoint.get("postflight") or {}).get(
                    "daemon_generation"
                ),
            }
        return {
            **ref,
            **{key: checkpoint.get(key) for key in ("status", "phase", "attempt", "ticket_key")},
            "issues": issues,
            **continuation,
        }
