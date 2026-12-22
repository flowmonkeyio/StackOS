"""Registered REST/CLI finance console contracts over the finance plugin owner."""

from __future__ import annotations

import re
import sys
from importlib import import_module
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from pydantic import ValidationError as PydanticValidationError

from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.mcp.errors import ToolNotGrantedError
from stackos.operations.spec import (
    OperationExample,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import RepositoryError, ValidationError

_LAZY_EXPORTS: dict[str, str] = {
    "FinanceConsole": "stackos.plugins.builtin_finance",
    "call_helper": "stackos.plugins.builtin_finance",
    "helpers": "stackos.plugins.builtin_finance",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


class SnapshotRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class FinanceSnapshotOut(SnapshotRef):
    schema_version: str
    read_at: str
    custody_issues: list[dict[str, Any]] = Field(default_factory=list)


class FinanceInput(MCPInput):
    project_id: StrictInt = Field(gt=0)
    workspace_ref: str = Field(
        min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"
    )
    # These human console contracts never derive authority from run tokens.
    run_token: None = None
    expected_etag: None = None
    idempotency_key: str | None = Field(
        default=None, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"
    )


class FinanceAccessInput(FinanceInput):
    access_generation: StrictInt = Field(ge=1)


class FinanceStatusInput(MCPInput):
    project_id: StrictInt = Field(gt=0)
    run_token: None = None
    idempotency_key: None = None


class FinanceComparisonInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_config = ConfigDict(extra="forbid")
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    clamped: bool | None = None


class FinanceQueryFilters(BaseModel):
    """Canonical query fields shared by operations and Finance request intake."""

    model_config = ConfigDict(extra="forbid")
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    comparison: FinanceComparisonInput | None = None
    recognition_basis: Literal["cash", "accrual"]
    date_basis: Literal["transaction", "posting", "issue", "cash"]
    timezone: str = Field(min_length=1, max_length=80)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    scope: Literal["business", "external-project"] = "business"
    external_project_ref: str | None = Field(default=None, min_length=1, max_length=240)
    kind: Literal["all", "expense", "income", "bill", "receipt"] = "all"
    account_ref: str | None = Field(default=None, max_length=240)
    category_ref: str | None = Field(default=None, max_length=240)
    counterparty_ref: str | None = Field(default=None, max_length=240)
    needs_review: bool | None = None
    q: str | None = Field(default=None, max_length=240)
    sort: Literal["date", "amount", "counterparty", "kind", "review"] = "date"
    descending: bool = False
    offset: StrictInt = Field(default=0, ge=0)
    limit: StrictInt = Field(default=50, ge=1, le=200)
    expected_snapshot: SnapshotRef | None = None


class FinanceQueryInput(FinanceAccessInput, FinanceQueryFilters):
    idempotency_key: None = None

    def query_arguments(self):
        fields = set(FinanceQueryInput.model_fields) - {
            "project_id",
            "response_mode",
            "run_token",
            "idempotency_key",
            "expected_etag",
        }
        return self.model_dump(mode="json", include=fields, exclude_none=True)


def _console_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,239}", value)
    )


def validate_console_metadata(metadata: dict[str, Any]) -> None:
    """Finance owns the bounded, reference-only browser analysis envelope."""
    allowed = {
        "workspace_ref",
        "access_generation",
        "source_snapshot",
        "query",
        "analysis_kind",
        "record_refs",
        "source_refs",
        "intent_key",
    }
    if set(metadata) - allowed:
        raise ValidationError("Browser local chat metadata must contain safe references")
    for key, value in metadata.items():
        if key == "source_snapshot":
            try:
                SnapshotRef.model_validate(value, strict=True)
            except PydanticValidationError:
                raise ValidationError("Invalid source snapshot reference") from None
        elif key == "access_generation":
            if type(value) is not int or value < 1:
                raise ValidationError("Invalid access generation")
        elif key in {"record_refs", "source_refs"}:
            if (
                not isinstance(value, list)
                or len(value) > 200
                or not all(_console_ref(x) for x in value)
            ):
                raise ValidationError("Invalid record references")
        elif key == "query":
            _validate_console_query(value)
        elif key == "analysis_kind":
            if not isinstance(value, str) or value not in {
                "spending",
                "opportunities",
                "collections",
                "cashflow",
                "review-records",
            }:
                raise ValidationError("Invalid analysis kind")
        elif not _console_ref(value):
            raise ValidationError("Invalid safe request reference")


def _validate_console_query(value: Any) -> None:
    if not isinstance(value, dict):
        raise ValidationError("Request filters must contain safe scope references")
    # Search text is private console state, never persisted as request metadata.
    if value.get("q") is not None and value.get("q") != "":
        raise ValidationError("Clear private search before requesting Finance analysis")
    query = dict(value)
    workspace_ref = query.pop("workspace_ref", None)
    generation = query.pop("access_generation", None)
    if workspace_ref is not None and not _console_ref(workspace_ref):
        raise ValidationError("Invalid safe request reference")
    if generation is not None and (type(generation) is not int or generation < 1):
        raise ValidationError("Invalid access generation")
    try:
        parsed = FinanceQueryFilters.model_validate(query, strict=True)
    except PydanticValidationError:
        raise ValidationError("Invalid Finance request filters") from None
    for key in ("account_ref", "category_ref", "counterparty_ref", "external_project_ref"):
        item = getattr(parsed, key)
        if item is not None and not _console_ref(item):
            raise ValidationError("Invalid filter reference")
    _sym("call_helper")(
        _sym("helpers")().normalize_query, parsed.model_dump(mode="json", exclude_none=True)
    )


class FinanceRecordGetInput(FinanceAccessInput):
    record_ref: str = Field(min_length=1, max_length=240)
    expected_snapshot: SnapshotRef | None = None
    idempotency_key: None = None


class FinanceMoneyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minor: str = Field(pattern=r"^-?\d+$", max_length=100)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    # A factory preserves optional input in generators that require schema defaults.
    exponent: StrictInt | None = Field(default_factory=lambda: None, ge=0, le=6)


class FinanceEditFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    business_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    amount: FinanceMoneyInput | None = None
    category: dict[str, Any] | None = None
    business_purpose: str | None = Field(default=None, max_length=2000)
    external_project_ref: str | None = Field(default=None, max_length=240)
    reporting: dict[str, Any] | None = None
    merchant: str | None = Field(default=None, max_length=240)
    account_ref: str | None = Field(default=None, max_length=240)


class FinanceEditIntent(FinanceAccessInput):
    request_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,159}$")
    expected_snapshot: SnapshotRef
    action: Literal[
        "create-bookkeeping",
        "correct-bookkeeping",
        "correct-receipt-facts",
        "propose-billing-correction",
    ]
    record_ref: str | None = Field(default=None, max_length=240)
    fields: FinanceEditFields
    source_refs: list[str] = Field(default_factory=list, max_length=200)
    attestation: str | None = Field(default=None, min_length=1, max_length=2000)
    reason: str = Field(min_length=1, max_length=2000)

    def intent_arguments(self):
        fields = set(FinanceEditIntent.model_fields) - {
            "project_id",
            "response_mode",
            "run_token",
            "idempotency_key",
            "expected_etag",
        }
        return self.model_dump(mode="json", include=fields, exclude_none=True)


class FinanceCommitInput(FinanceEditIntent):
    preview_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class FinanceEvidenceReadInput(FinanceAccessInput):
    attachment_ref: str = Field(min_length=1, max_length=240)
    expected_snapshot: SnapshotRef
    idempotency_key: None = None


class FinanceReportRenderInput(FinanceQueryInput):
    format: Literal["json", "csv", "markdown"] = "markdown"
    report_kind: Literal["period", "analysis"] = "period"
    analysis_request_id: StrictInt | None = Field(default=None, gt=0)


class FinanceAccessOut(BaseModel):
    access_id: str
    project_id: int
    workspace_ref: str
    backend_key: Literal["local-json"]
    modes: list[str]
    generation: int
    readiness: Literal["ready"] = "ready"
    snapshot: FinanceSnapshotOut | None = None


class FinanceStatusOut(BaseModel):
    project_id: int
    readiness: str
    access: list[FinanceAccessOut]


class FinanceMoneyOut(BaseModel):
    precision_basis: str | None = Field(
        default_factory=lambda: None, exclude_if=lambda value: value is None
    )
    precision_warning: str | None = Field(
        default_factory=lambda: None, exclude_if=lambda value: value is None
    )
    minor: str
    currency: str
    exponent: int | None = None


class FinanceAccountFilterOptionOut(BaseModel):
    value: str
    label: str | None
    aliases: list[str]


class FinanceCounterpartyFilterOptionOut(BaseModel):
    value: str
    label: str | None


class FinanceFilterOptionsOut(BaseModel):
    accounts: list[FinanceAccountFilterOptionOut]
    counterparties: list[FinanceCounterpartyFilterOptionOut]


class FinanceProjectionOut(BaseModel):
    snapshot: FinanceSnapshotOut
    query: dict[str, Any]
    rows: list[dict[str, Any]]
    page: dict[str, Any]
    metrics_by_currency: list[dict[str, Any]]
    breakdowns: Any
    trend: Any
    review_items: list[dict[str, Any]]
    coverage: dict[str, Any]
    exclusions: list[dict[str, Any]]
    undated_or_period_only: list[str]
    reporting_defaults: dict[str, str] | None = Field(default_factory=lambda: None)
    filter_options: FinanceFilterOptionsOut | None = Field(default_factory=lambda: None)
    record_labels: dict[str, str] = Field(default_factory=dict)
    warnings: list[str]
    comparison: dict[str, Any] | None = None


class FinanceCorrectionHistoryItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    correction_ref: str
    status: Literal["applied"]
    superseded_ref: str
    replacement_ref: str
    reason: str
    actor: str | None
    at: str | None
    decision_ref: str | None
    evidence_refs: list[str]
    source_refs: list[str]


class FinanceRecordOut(BaseModel):
    requested_ref: str
    current_ref: str
    collection: str
    record: dict[str, Any]
    original: dict[str, Any]
    amount: FinanceMoneyOut | None = None
    reporting: dict[str, Any] | None = None
    lineage: list[str]
    correction_history: list[FinanceCorrectionHistoryItemOut] = Field(default_factory=list)
    source_refs: list[str]
    evidence: list[dict[str, Any]]
    document_summary: dict[str, Any] | None = None
    editable_fields: list[str]
    provider_fields_editable: Literal[False] = False


class FinancePreviewOut(BaseModel):
    preview_digest: str
    source_snapshot: FinanceSnapshotOut
    changed_refs: list[str]
    diff: dict[str, Any]
    state: str
    financial_decision_adopted: Literal[False] = False


class FinanceCommitOut(BaseModel):
    request_id: str
    changed_refs: list[str]
    snapshot: FinanceSnapshotOut
    reread_result: str
    idempotency_replay: bool


class FinanceContentOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    state: str
    content_base64: str | None = None
    content_type: str | None = None
    filename: str | None = None
    snapshot: FinanceSnapshotOut | None = None
    sha256: str | None = None
    bytes: int | None = None
    inline_allowed: bool | None = None
    disposition: str | None = None
    request_id: int | None = None
    next_action: str | None = None
    result: dict[str, Any] | None = None
    report: str | None = None


def _api_values(value):
    # Original record observations retain their keys, but minor-unit integers
    # cross JavaScript as exact decimal strings rather than rounded JSON numbers.
    if isinstance(value, dict):
        return {
            k: str(v) if k.endswith("_minor") and type(v) is int else _api_values(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_api_values(v) for v in value]
    return value


def _handler(method, output, *, write=False):
    async def execute(inp, ctx, emitter):
        if ctx.extras.get("surface") != "rest" or ctx.extras.get("trusted_local_admin") is not True:
            raise ToolNotGrantedError("Finance console requires authenticated local REST authority")
        settings = ctx.extras.get("settings")
        if settings is None:
            raise ToolNotGrantedError("Finance console configuration unavailable")
        try:
            result = getattr(_sym("FinanceConsole")(ctx.session, settings), method)(inp)
        except (OSError, ValueError, KeyError, TypeError):
            raise RepositoryError(
                "Finance operation requires repair",
                data={
                    "finance_code": "unreadable_or_invalid_workspace",
                    "next_action": "inspect_and_retry",
                },
            ) from None
        try:
            data = output.model_validate(_api_values(result))
        except PydanticValidationError:
            raise RepositoryError(
                "Finance output contract failed",
                data={
                    "finance_code": "output_contract_invalid",
                    "next_action": "reconcile_and_repair",
                },
            ) from None
        return (
            WriteEnvelope(data=data, project_id=inp.project_id, run_id=ctx.run_id)
            if write
            else data
        )

    return execute


def operation_specs() -> list[OperationSpec]:
    rows = (
        (
            "finance.status",
            FinanceStatusInput,
            FinanceStatusOut,
            "status",
            True,
            False,
        ),
        ("finance.query", FinanceQueryInput, FinanceProjectionOut, "query", False, False),
        ("finance.record.get", FinanceRecordGetInput, FinanceRecordOut, "record", False, False),
        ("finance.record.preview", FinanceEditIntent, FinancePreviewOut, "preview", False, False),
        ("finance.record.commit", FinanceCommitInput, FinanceCommitOut, "commit", True, False),
        (
            "finance.evidence.read",
            FinanceEvidenceReadInput,
            FinanceContentOut,
            "evidence",
            False,
            True,
        ),
        (
            "finance.report.render",
            FinanceReportRenderInput,
            FinanceContentOut,
            "report",
            False,
            True,
        ),
    )
    return [
        OperationSpec(
            name=name,
            summary="Inspect or manage the project's private Finance data.",
            input_model=inp,
            output_model=WriteEnvelope.__class_getitem__(out) if write else out,
            handler=_handler(method, out, write=write),
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=False),
                rest=OperationSurface(
                    enabled=True, browser_safe=True, path=f"/api/v1/operations/{name}/call"
                ),
                cli=OperationSurface(enabled=True, command=f"ops call {name}"),
            ),
            purpose="Authenticated project Finance console with managed storage and writer checks.",
            prerequisites=(
                "Enable finance. Open finance.status to initialize or verify project storage.",
            ),
            examples=(
                OperationExample(
                    title="Initialize or inspect private project Finance storage",
                    arguments={"project_id": 1},
                    notes="finance.status initializes storage and preserves existing data. "
                    "Never supply a root, actor or provider status to record/report calls.",
                ),
            )
            if name == "finance.status"
            else (),
            returns=(
                "Current snapshot/record refs, explicit readiness/repair or verified safe receipt.",
            )
            + (
                (
                    "Query includes current observed account/counterparty filter options before "
                    "filters and pagination; labels require canonical metadata.",
                )
                if name == "finance.query"
                else ()
            ),
            mutating=write,
            grant_policy="local-admin-console-write" if write else "local-admin-console-read",
            idempotency_policy="handler" if write else "dispatcher",
            response_policy=OperationResponsePolicy(
                default_mode="raw" if content else "compact",
                allowed_modes=("raw",) if content else ("compact", "raw"),
                ack_safe=False,
                raw_only_reason="Preserve exact private bytes and state." if content else None,
                compact_notes=(
                    "Keep source revision/hash, page, coverage, issues and retry outcomes.",
                )
                + (
                    ("Keep complete filter_options and exact aliases.",)
                    if name == "finance.query"
                    else ()
                ),
            ),
        )
        for name, inp, out, method, write, content in rows
    ]
