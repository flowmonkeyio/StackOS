"""Default MCP cost and budget reads against isolated audit rows."""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Session

from stackos.db.models import (
    IntegrationBudget,
    Project,
    Run,
    RunKind,
    RunStatus,
    RunStep,
    RunStepStatus,
)

from .conftest import MCPClient


def test_default_cost_reads_preserve_month_breakdown_and_complete_total(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]
    with Session(mcp_client.test_client.app.state.engine) as session:
        others = [
            Project(slug=f"project-{n}", name=f"Project {n}", domain="test.example", locale="en-US")
            for n in range(25)
        ]
        session.add_all(others)
        session.flush()
        for pid in [project_id, *(project.id for project in others)]:
            run = Run(
                project_id=pid,
                started_at=datetime(2025, 12, 14),
                kind=RunKind.ACTION,
                status=RunStatus.SUCCESS,
            )
            session.add(run)
            session.flush()
            session.add(
                RunStep(
                    run_id=run.id,
                    step_index=0,
                    skill_name="audit",
                    status=RunStepStatus.SUCCESS,
                    cost_cents=123,
                )
            )
        session.commit()
    request = {"project_id": project_id, "month": "2025-12"}
    for operation in ("cost.queryProject", "run.cost"):
        data = mcp_client.call_tool_structured(operation, request)["data"]
        assert data == {
            **request,
            "period_start": "2025-12-01T00:00:00",
            "period_end": "2026-01-01T00:00:00",
            "total_cents": 123,
            "by_kind_cents": {"action": 123},
        }
        empty = mcp_client.call_tool_structured(operation, {**request, "month": "2026-01"})
        assert empty["data"]["total_cents"] == 0
        assert empty["data"]["by_kind_cents"] == {}
    aggregate = mcp_client.call_tool_structured("cost.queryAll", {"month": "2025-12"})["data"]
    assert aggregate["grand_total_cents"] == 26 * 123
    assert aggregate["by_kind_cents"] == {"action": 26 * 123}
    assert len(aggregate["by_project"]) == 25
    assert aggregate["by_project_count"] == 26
    assert aggregate["by_project_truncated"] is True
    assert "response_mode=raw" in aggregate["by_project_recovery"]
    raw = mcp_client.call_tool_structured(
        "cost.queryAll", {"month": "2025-12", "response_mode": "raw"}
    )
    assert len(raw["by_project"]) == 26
    for key, row in aggregate["by_project"].items():
        assert row == raw["by_project"][key]


def test_default_budget_reads_preserve_limits_and_usage(
    mcp_client: MCPClient, seeded_project: dict
):
    pid = seeded_project["data"]["id"]
    with Session(mcp_client.test_client.app.state.engine) as session:
        session.add_all(
            [
                IntegrationBudget(
                    project_id=pid,
                    kind=f"fixture-{n:02}",
                    monthly_budget_usd=12.50,
                    current_month_spend=7.25,
                    current_month_calls=4,
                    alert_threshold_pct=70,
                    qps=1.5,
                )
                for n in range(26)
            ]
        )
        session.commit()
    request = {"project_id": pid}
    page = mcp_client.call_tool_structured("budget.list", request)
    raw = mcp_client.call_tool_structured("budget.list", {**request, "response_mode": "raw"})
    assert page["count"] == len(page["items"]) == 25
    assert page["total_estimate"] == len(raw["items"]) == 26
    assert page["items"] == raw["items"][:25]
    assert page["items_truncated"] is True
    assert "budget.queryProject" in page["items_recovery"]
    row = mcp_client.call_tool_structured("budget.queryProject", {**request, "kind": "fixture-25"})[
        "data"
    ]
    assert row == raw["items"][-1]
    assert row["monthly_budget_usd"] == 12.50
    assert row["current_month_spend"] == 7.25
    assert row["current_month_calls"] == 4
    assert row["alert_threshold_pct"] == 70
    assert row["qps"] == 1.5
