"""Explicit installation-wide managed upgrades, never project-agent authority."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.access_policy import ServerAccessPolicy
from stackos.operations.spec import (
    OperationExample,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import ValidationError
from stackos.repositories.managed_upgrades import ManagedUpgradeRepository


class UpgradeStatusInput(MCPInput):
    model_config = ConfigDict(extra="forbid")
    response_mode: Literal["compact", "raw", "standard", "verbose"] = "compact"
    upgrade_id: str | None = Field(default=None, min_length=1, max_length=160)


class PrepareUpgradeInput(UpgradeStatusInput):
    upgrade_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,160}$")
    source_identity: str = Field(min_length=1, max_length=240)
    target_identity: str = Field(min_length=1, max_length=240)
    expected_revision: int = Field(ge=0, strict=True)


class FinishUpgradeInput(UpgradeStatusInput):
    upgrade_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,160}$")
    target_identity: str = Field(min_length=1, max_length=240)
    expected_revision: int = Field(ge=0, strict=True)
    daemon_generation: str = Field(min_length=1, max_length=160)
    doctor_exit_code: int = Field(strict=True)
    doctor_evidence_ref: str = Field(min_length=1, max_length=500)


class UpgradeRuntimeOut(BaseModel):
    running_identity: str
    daemon_generation: str


class UpgradeCheckpointRefOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: int
    task_id: int
    task_key: str
    handoff_id: str


class UpgradeCheckpointOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: int | None = None
    task_id: int | None = None
    task_key: str | None = None
    handoff_id: str | None = None
    status: str | None = None
    issues: list[str] | None = None
    continuation_state: str | None = None
    continuation_generation: str | None = None


class ManagedUpgradeOut(BaseModel):
    """Status and checkpoint receipt for an installation-wide managed upgrade."""

    model_config = ConfigDict(extra="allow")

    status: str
    revision: int
    checkpoint_refs: list[UpgradeCheckpointRefOut] = Field(default_factory=list)
    upgrade_id: str | None = None
    source_identity: str | None = None
    target_identity: str | None = None
    fenced: bool | None = None
    postflight: dict[str, Any] | None = None
    checkpoints: list[UpgradeCheckpointOut] | None = None
    recovery_required: bool | None = None
    runtime: UpgradeRuntimeOut | None = None


def runtime_identity() -> str:
    """Identify staged CLI inputs using the same contract as the running daemon."""
    import stackos
    from stackos.mcp.bridge.diagnostics import _build_identity

    build = _build_identity()
    digest = build["build_info_sha256"]
    kind = "build-info"
    if digest is None:
        kind = "python-source"
        fingerprint = sha256()
        root = Path(stackos.__file__).parent
        for path in sorted(root.rglob("*.py")):
            fingerprint.update(json.dumps(str(path.relative_to(root))).encode())
            fingerprint.update(sha256(path.read_bytes()).digest())
        digest = fingerprint.hexdigest()
    return f"{build['version']}:{kind}:sha256:{digest}"


def upgrade_runtime(scheduler: Any) -> dict[str, str]:
    """Freeze the actual target package/source identity once per daemon generation."""
    from stackos.task_delivery import _admission_id

    identity: str | None = getattr(scheduler, "managed_upgrade_identity", None)
    if identity is None:
        identity = runtime_identity()
        scheduler.managed_upgrade_identity = identity
    return {"running_identity": identity, "daemon_generation": _admission_id(scheduler)}


def _runtime_result(result: dict[str, Any], ctx: MCPContext) -> dict[str, Any]:
    return {**result, "runtime": upgrade_runtime(ctx.extras["scheduler"])}


def _authorize(inp: UpgradeStatusInput, ctx: MCPContext) -> None:
    if (
        ctx.extras.get("surface") != "rest"
        or ctx.extras.get("auth_scope") != "daemon-admin"
        or ctx.extras.get("trusted_local_admin") is not True
        or inp.run_token is not None
    ):
        raise ToolNotGrantedError(
            "Managed upgrade requires explicit installation administrator authority",
            data={"code": "local_admin_required", "next_action": "use_local_admin_rest_or_cli"},
        )


async def upgrade_status(
    inp: UpgradeStatusInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> dict[str, Any]:
    _authorize(inp, ctx)
    runtime = upgrade_runtime(ctx.extras["scheduler"])
    return _runtime_result(
        ManagedUpgradeRepository(context_target(ctx)).status(
            inp.upgrade_id, daemon_generation=runtime["daemon_generation"]
        ),
        ctx,
    )


async def prepare_upgrade(
    inp: PrepareUpgradeInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> WriteEnvelope[dict[str, Any]]:
    from stackos.task_delivery import prepare_managed_upgrade

    _authorize(inp, ctx)
    scheduler = ctx.extras.get("scheduler")
    factory = ctx.extras.get("session_factory")
    if scheduler is None or factory is None:
        raise ValidationError("Upgrade preparation requires the running local daemon")
    result = await run_in_threadpool(
        prepare_managed_upgrade,
        session_factory=factory,
        scheduler=scheduler,
        upgrade_id=inp.upgrade_id,
        source_identity=inp.source_identity,
        target_identity=inp.target_identity,
        expected_revision=inp.expected_revision,
    )
    return WriteEnvelope(data=_runtime_result(result, ctx))


async def finish_upgrade(
    inp: FinishUpgradeInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> WriteEnvelope[dict[str, Any]]:
    from stackos.task_delivery import finish_managed_upgrade

    _authorize(inp, ctx)
    from stackos.api.health import _check_db

    scheduler = ctx.extras.get("scheduler")
    factory = ctx.extras.get("session_factory")
    if scheduler is None or factory is None:
        raise ValidationError("Upgrade continuation requires the running local daemon")
    runtime = upgrade_runtime(scheduler)
    result = await run_in_threadpool(
        finish_managed_upgrade,
        session_factory=factory,
        scheduler=scheduler,
        upgrade_id=inp.upgrade_id,
        target_identity=inp.target_identity,
        expected_revision=inp.expected_revision,
        postflight={
            "target_identity": runtime["running_identity"],
            "daemon_generation": inp.daemon_generation,
            "health_ok": bool(
                scheduler.running and _check_db(ctx.session.get_bind().engine) == "ok"
            ),
            "doctor_exit_code": inp.doctor_exit_code,
            "doctor_evidence_ref": inp.doctor_evidence_ref,
        },
    )
    return WriteEnvelope(data=_runtime_result(result, ctx))


def operation_specs() -> list[OperationSpec]:
    return [
        OperationSpec(
            name=name,
            summary=summary,
            input_model=model,
            output_model=WriteEnvelope[ManagedUpgradeOut] if mutating else ManagedUpgradeOut,
            handler=handler,
            mutating=mutating,
            grant_policy="local-admin-maintenance",
            server_access=ServerAccessPolicy(mode="standalone_only"),
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=False),
                rest=OperationSurface(
                    enabled=True, browser_safe=False, path=f"/api/v1/operations/{name}/call"
                ),
                cli=OperationSurface(enabled=True, command=f"ops call {name}"),
            ),
            response_policy=OperationResponsePolicy(
                default_mode="compact",
                allowed_modes=("compact", "raw"),
                ack_safe=False,
                compact_notes=(
                    "Retain build identity, revision, fence, checkpoint refs, continuation state, "
                    "recovery_required and repair context.",
                ),
            ),
            purpose=(
                "Prepare, inspect or explicitly finish a managed upgrade through one owner. "
                "Finish requires the intended running target, current daemon generation, healthy "
                "database/scheduler and local-admin doctor exit/evidence. Safe checkpoints rejoin "
                "the existing queue once at their retained phase; unsafe checkpoints stay held. "
                "A committed pending continuation requires explicit finish and current postflight; "
                "only a proven never-dispatched cursor can rebind after generation loss. "
                "Startup alone never resumes work."
            ),
            prerequisites=("Explicit installation administrator authority; no project/run token.",),
            returns=(
                "Upgrade identity/revision, fence status and task-owned checkpoint references.",
            ),
            examples=(OperationExample(title="Inspect active upgrade", arguments={}),)
            if not mutating
            else (
                OperationExample(
                    title="Finish managed upgrade"
                    if name.endswith("finishUpgrade")
                    else "Prepare managed upgrade",
                    arguments={
                        "upgrade_id": "upgrade-123",
                        "target_identity": "<intended target runtime identity>",
                        "expected_revision": 2,
                        "daemon_generation": "<target upgradeStatus runtime generation>",
                        "doctor_exit_code": 0,
                        "doctor_evidence_ref": "<target doctor command receipt>",
                    }
                    if name.endswith("finishUpgrade")
                    else {
                        "upgrade_id": "upgrade-123",
                        "source_identity": "source-build",
                        "target_identity": "target-build",
                        "expected_revision": 0,
                    },
                ),
            ),
        )
        for name, summary, model, handler, mutating in (
            (
                "maintenance.upgradeStatus",
                "Inspect managed-upgrade preparation.",
                UpgradeStatusInput,
                upgrade_status,
                False,
            ),
            (
                "maintenance.prepareUpgrade",
                "Fence and quiesce task delivery for a managed upgrade.",
                PrepareUpgradeInput,
                prepare_upgrade,
                True,
            ),
            (
                "maintenance.finishUpgrade",
                "Continue validated managed-upgrade checkpoints through the existing queue.",
                FinishUpgradeInput,
                finish_upgrade,
                True,
            ),
        )
    ]
