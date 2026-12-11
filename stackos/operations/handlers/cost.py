"""``cost.*`` tools — per-project + cross-project cost aggregation.

Aggregates ``run_steps.cost_cents`` per ``runs.kind`` for a given month.
M3 returns whatever's accumulated (zeros if no integration calls have
been recorded yet).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import MCPInput
from stackos.mcp.streaming import ProgressEmitter
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.runs import RunRepository

# ---------------------------------------------------------------------------
# Inputs & Outputs.
# ---------------------------------------------------------------------------


class CostQueryProjectInput(MCPInput):
    """Sum cost_cents per kind for a project + month."""

    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"example": {"project_id": 1, "month": "2026-05"}}
    )

    project_id: int
    month: str | None = None


class CostQueryAllInput(MCPInput):
    """Sum cost_cents across every project for a month."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {"month": "2026-05"}})

    month: str | None = None


class ProjectCostOut(BaseModel):
    """Monthly audited cost breakdown for a single project."""

    project_id: int
    month: str
    period_start: str
    period_end: str
    by_kind_cents: dict[str, int]
    total_cents: int


class AllProjectsCostOut(BaseModel):
    """Monthly audited cost rollup across all visible projects."""

    month: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    grand_total_cents: int
    by_kind_cents: dict[str, int]
    by_project: dict[int, ProjectCostOut]


# ---------------------------------------------------------------------------
# Handlers.
# ---------------------------------------------------------------------------


async def _cost_query_project(
    inp: CostQueryProjectInput, ctx: MCPContext, _emit: ProgressEmitter
) -> ProjectCostOut:
    return ProjectCostOut.model_validate(
        RunRepository(context_target(ctx)).cost(inp.project_id, month=inp.month)
    )


async def _cost_query_all(
    inp: CostQueryAllInput, ctx: MCPContext, _emit: ProgressEmitter
) -> AllProjectsCostOut:
    """Roll up costs across every project for ``month``.

    Mirrors ``GET /api/v1/cost?month=`` (PLAN.md L778). We iterate each
    project and combine the per-project envelopes; M9 may switch to a
    SQL-side group-by once query volume justifies it, but at M3 the
    project count is small enough that the loop is fine.
    """
    target = context_target(ctx)
    repo = RunRepository(target)
    project_ids = ProjectRepository(target).list_ids()
    by_project: dict[int, ProjectCostOut] = {}
    grand_total_cents = 0
    aggregated_by_kind: dict[str, int] = {}
    sample_period: dict[str, str] = {}
    for project_id in project_ids:
        per = ProjectCostOut.model_validate(repo.cost(project_id, month=inp.month))
        by_project[project_id] = per
        grand_total_cents += per.total_cents
        for kind, cents in per.by_kind_cents.items():
            aggregated_by_kind[kind] = aggregated_by_kind.get(kind, 0) + cents
        sample_period = {
            "period_start": per.period_start,
            "period_end": per.period_end,
            "month": per.month,
        }
    return AllProjectsCostOut(
        month=(sample_period.get("month") or inp.month),
        period_start=sample_period.get("period_start"),
        period_end=sample_period.get("period_end"),
        grand_total_cents=grand_total_cents,
        by_kind_cents=aggregated_by_kind,
        by_project=by_project,
    )
