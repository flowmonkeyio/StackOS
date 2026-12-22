"""Read projections of the setup owner's current and retained workflow evidence."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from stackos.repositories.base import ValidationError
from stackos.repositories.detail_reads import json_detail_page

if TYPE_CHECKING:
    from stackos.operations.project_setup_state import ProjectSetupGetInput
    from stackos.repositories.project_setup_schema import ProjectSetupOut

SetupDetailField = Literal["available_sources", "successful", "latest_result"]


class ProjectSetupDetailOut(BaseModel):
    kind: Literal["project_setup_detail"] = "project_setup_detail"
    project_id: int
    workflow_key: str
    receipt_id: int | None
    read_revision: int
    field: SetupDetailField
    source_ref: str | None
    snapshot: str
    content_type: Literal["application/json"] = "application/json"
    encoding: Literal["utf-8"] = "utf-8"
    content_part: str
    offset_bytes: int
    returned_bytes: int
    total_bytes: int
    sha256: str
    next_offset_bytes: int | None
    has_more: bool
    value_complete: bool
    next_arguments: dict[str, Any] | None


def _identities(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in source.items() if k != "content"} for source in sources]


def add_setup_evidence_index(compact: dict[str, Any], workflow: dict[str, Any]) -> None:
    """Only a scoped compact read needs a source index. Never clip an identity."""
    # A managed attempt can include all inline instructions and answers, even
    # when the caller wants one workflow. Keep navigation and mark the omission.
    attempt = compact.get("current_attempt")
    if attempt and len(json.dumps(attempt)) > 32768:
        compact["current_attempt"] = {
            key: attempt[key]
            for key in (
                "attempt_ref",
                "root_request_id",
                "request_id",
                "revision",
                "mode",
                "requested_scope",
                "entry_kind",
                "status",
                "partial_changes_possible",
            )
            if key in attempt
        }
        compact["current_attempt_truncated"] = True
    sources = _identities(workflow["available_sources"])
    args = {"workflow_key": workflow["workflow_key"], "detail_field": "available_sources"}
    result: dict[str, Any] = {
        "available_sources_count": len(sources),
        "source_recovery": "Use detail_field=available_sources or the receipt's detail_field. "
        "Add source_ref from that field for one full snapshot.",
    }
    if len(json.dumps(sources)) <= 65536:
        result["available_sources"] = sources
    else:
        result["available_sources_recovery"] = args
    for field in ("successful", "latest_result"):
        receipt = workflow[field]
        result[field] = (
            {
                "status": receipt["status"],
                "result_ref": receipt["result_ref"],
                "detail_field": field,
            }
            if receipt
            else None
        )
    compact["workflows"][0].update(result)


def _select(workflow: dict[str, Any], field: SetupDetailField, source_ref: str | None) -> Any:
    value = workflow[field]
    if value is None:
        raise ValidationError("No setup receipt matches detail_field for this workflow")
    current = field == "available_sources"
    proof = None if current else value.get("verification")
    sources = value if current else (proof or {}).get("sources", [])
    if source_ref is not None:
        matches = [source for source in sources if source["ref"] == source_ref]
        if len(matches) != 1 or matches[0].get("content") is None:
            raise ValidationError("source_ref must match one available snapshot in detail_field")
        return matches[0]
    if current:
        return _identities(sources)
    if proof:
        return {**value, "verification": {**proof, "sources": _identities(sources)}}
    return value


def project_setup_detail(
    state: ProjectSetupOut, inp: ProjectSetupGetInput
) -> ProjectSetupDetailOut:
    if not inp.detail_field or len(state.workflows) != 1:
        raise ValidationError("Select one workflow and one setup detail_field")
    workflow = state.workflows[0]
    if inp.detail_field == "available_sources" and workflow.status == "source_unavailable":
        raise ValidationError("Current sources unavailable. Inspect the scoped setup diagnostic.")
    data = workflow.model_dump(mode="json")
    # Files may change between reads without a receipt write. Pin the effective
    # source identities as well as the receipt revision and selected location.
    scope = {
        "project_id": state.project_id,
        "workflow_key": workflow.workflow_key,
        "receipt_id": workflow.receipt_id,
        "read_revision": workflow.revision,
        "field": inp.detail_field,
        "source_ref": inp.source_ref,
    }
    snapshot = hashlib.sha256(
        json.dumps([scope, _identities(data["available_sources"])], sort_keys=True).encode()
    ).hexdigest()
    if inp.detail_snapshot and inp.detail_snapshot != snapshot:
        raise ValidationError(
            "Setup selection or sources changed; restart with a scoped compact read",
            data={"reason": "setup_snapshot_changed"},
        )
    page = json_detail_page(
        _select(data, inp.detail_field, inp.source_ref),
        offset=inp.detail_offset_bytes,
        limit=inp.detail_max_bytes,
        expected_sha256=inp.detail_sha256,
        changed_reason="setup_detail_changed",
    )
    continuation = None
    if page["has_more"]:
        continuation = {
            "project_id": state.project_id,
            "workflow_key": workflow.workflow_key,
            "detail_field": inp.detail_field,
            **({"source_ref": inp.source_ref} if inp.source_ref else {}),
            "detail_offset_bytes": page["next_offset_bytes"],
            "detail_max_bytes": inp.detail_max_bytes,
            "detail_sha256": page["sha256"],
            "detail_snapshot": snapshot,
        }
    return ProjectSetupDetailOut.model_validate(
        {**scope, "snapshot": snapshot, **page, "next_arguments": continuation}
    )
