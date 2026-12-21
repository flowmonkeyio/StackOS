"""Run-plan operation compatibility surface."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from stackos.operations.run_plans.schemas import (
    RunPlanAbortInput,
    RunPlanCheckConsistencyInput,
    RunPlanClaimStepInput,
    RunPlanCreateInput,
    RunPlanGetInput,
    RunPlanGetStepInput,
    RunPlanListInput,
    RunPlanRecordStepInput,
    RunPlanRecoverInput,
    RunPlanReopenInput,
    RunPlanStartInput,
    RunPlanUpdateInput,
    RunPlanValidateInput,
)
from stackos.operations.run_plans.specs import operation_specs

if TYPE_CHECKING:
    from stackos.operations.run_plans.handlers import (
        run_plan_abort,
        run_plan_check_consistency,
        run_plan_claim_step,
        run_plan_create,
        run_plan_get,
        run_plan_get_step,
        run_plan_list,
        run_plan_record_step,
        run_plan_recover,
        run_plan_reopen,
        run_plan_start,
        run_plan_update,
        run_plan_validate,
    )

_HANDLER_NAMES: frozenset[str] = frozenset(
    {
        "run_plan_abort",
        "run_plan_check_consistency",
        "run_plan_claim_step",
        "run_plan_create",
        "run_plan_get",
        "run_plan_get_step",
        "run_plan_list",
        "run_plan_record_step",
        "run_plan_recover",
        "run_plan_reopen",
        "run_plan_start",
        "run_plan_update",
        "run_plan_validate",
    }
)


def __getattr__(name: str) -> Any:
    if name in _HANDLER_NAMES:
        value = getattr(import_module("stackos.operations.run_plans.handlers"), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "RunPlanAbortInput",
    "RunPlanCheckConsistencyInput",
    "RunPlanClaimStepInput",
    "RunPlanCreateInput",
    "RunPlanGetInput",
    "RunPlanGetStepInput",
    "RunPlanListInput",
    "RunPlanRecordStepInput",
    "RunPlanRecoverInput",
    "RunPlanReopenInput",
    "RunPlanStartInput",
    "RunPlanUpdateInput",
    "RunPlanValidateInput",
    "operation_specs",
    "run_plan_abort",
    "run_plan_check_consistency",
    "run_plan_claim_step",
    "run_plan_create",
    "run_plan_get",
    "run_plan_get_step",
    "run_plan_list",
    "run_plan_record_step",
    "run_plan_recover",
    "run_plan_reopen",
    "run_plan_start",
    "run_plan_update",
    "run_plan_validate",
]
