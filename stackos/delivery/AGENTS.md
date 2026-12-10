# Task Delivery Agent Notes

Read with the [root guide](../../AGENTS.md),
[architecture](../../docs/architecture.md),
[operations ownership notes](../operations/AGENTS.md),
[repository ownership notes](../repositories/AGENTS.md), and
[local runtime ownership notes](../local_runtime/AGENTS.md).

## Ownership Map

- [`../task_delivery.py`](../task_delivery.py) is the live orchestration root
  (`start_delivery`, `run_delivery`, `abort_run_plan`, `abort_audit_run`,
  `reject_manual_task_delivery`) and compatibility facade re-exporting all
  extracted collaborators and mutable test seams.
- [`capacity.py`](capacity.py) owns project concurrency reads (`delivery_capacity`),
  admission serialization (`lock_delivery_admission`), slot queueing and
  reservation/release (`queue_delivery`, `reserve_delivery`, `drain_delivery`,
  `release_delivery`, `request_delivery_drain`), missed-launch handling, and
  daemon-start continuation (`continue_delivery`).
- [`worktree.py`](worktree.py) owns Git/archive candidate validation,
  cleanliness checks, worktree snapshots, directory exclusion, and evidence-only
  candidate continuation (`run_git`, `committed_head`, `candidate_commit`,
  `baseline`, `worktree_snapshot`, `snapshot_integrity`, `launch_baseline`,
  `owned_work_receipt`, `require_delivery_directory`).
- [`connected.py`](connected.py) owns connected-computer invocation handoff
  (`run_connected_agent`), durable/transport execution-state joining
  (`connection_execution_state`), server startup interruption fencing
  (`mark_interrupted_connected_deliveries`), and owner-attested reconciliation
  (`reconcile_connected_delivery`).
- [`managed_upgrade.py`](managed_upgrade.py) owns managed upgrade checkpoints,
  settings/authority/evidence digests, quiescence preparation
  (`prepare_managed_upgrade`), checkpoint validation
  (`validate_upgrade_checkpoint`), and postflight continuation
  (`finish_managed_upgrade`).
- [`roles.py`](roles.py) owns role/preset/model resolution
  (`resolve_delivery_settings`, `workflow_agent_assignments`), execution
  requirement checks, work-prompt projection (`work_prompt_copy`,
  `ticket_prompt_copy`, `assignment_occurrence`), and bounded report-correction
  contracts.

## Public Collaborators Consumed by `local_runtime`

- [`../local_runtime/native.py`](../local_runtime/native.py) consumes
  `stackos.delivery.worktree.candidate_commit`.
- [`../local_runtime/source.py`](../local_runtime/source.py) consumes
  `stackos.delivery.worktree.baseline`, `candidate_commit`, and `run_git`.
- Never add private `_`-prefixed imports from `stackos.local_runtime` into
  `stackos.delivery` or `stackos.task_delivery`.

## Transaction, Lock & Seam Invariants

- Lock ordering is fixed: `managed_launch_lock` -> `InvocationExchange._lock`.
  Never acquire `managed_launch_lock` inside `InvocationExchange._lock`.
- Database admission locks (`LOCK TABLE tracker_tasks` / `BEGIN IMMEDIATE`) and
  `managed_launch_lock` guard durable admission/publication transitions only —
  never hold them across subprocess execution, scheduler `add_job`, or
  `retire_invocation` waits.
- Background jobs spawned from server mode must carry a verified owner
  `ExecutionContext` via `bound_session_factory` so server engines fail closed.
- Extracted modules resolve mutable seam attributes (such as `managed_launch_lock`,
  `_git`, `run_agent`, `run_delivery`, `drain_delivery`, `_request_delivery_drain`,
  `_checkpoint_task`, `resolve_delivery_settings`, `MAX_REPAIR_PASSES`) through
  [`_seam.py`](_seam.py) against `stackos.task_delivery` so existing
  `monkeypatch.setattr(task_delivery, ...)` tests keep intercepting without edits.

## Focused Verification

- [`tests/unit/test_phase_s3_types_and_openapi.py`](../../tests/unit/test_phase_s3_types_and_openapi.py)
- [`tests/integration/test_repositories/test_task_delivery.py`](../../tests/integration/test_repositories/test_task_delivery.py)
- [`tests/integration/test_repositories/test_task_capacity.py`](../../tests/integration/test_repositories/test_task_capacity.py)
- [`tests/integration/test_repositories/test_managed_upgrade.py`](../../tests/integration/test_repositories/test_managed_upgrade.py)
- [`tests/integration/test_repositories/test_upgrade_continuation.py`](../../tests/integration/test_repositories/test_upgrade_continuation.py)
- [`tests/integration/test_routes/test_connected_delivery.py`](../../tests/integration/test_routes/test_connected_delivery.py)
- [`tests/integration/test_routes/test_local_runtime_abort.py`](../../tests/integration/test_routes/test_local_runtime_abort.py)
- [`tests/integration/test_routes/test_local_runtime_reconnect.py`](../../tests/integration/test_routes/test_local_runtime_reconnect.py)
