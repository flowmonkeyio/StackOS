"""Operation spec registration for tracker operations."""

from __future__ import annotations

from typing import Any

from stackos.mcp.contract import WriteEnvelope
from stackos.operations._helpers import lazy_handler, operation_spec
from stackos.operations.spec import (
    OperationExample,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.operations.tracker.capacity import operation_specs as capacity_specs
from stackos.operations.tracker.schemas import (
    TrackerActiveTasksAllInput,
    TrackerActiveTasksInput,
    TrackerAgentStatsAllInput,
    TrackerAgentStatsInput,
    TrackerChangedInput,
    TrackerConfigureDeliveryInput,
    TrackerControlDeliveryInput,
    TrackerCreateTaskInput,
    TrackerCreateTicketInput,
    TrackerGetInput,
    TrackerHistoryInput,
    TrackerLinkRunPlanInput,
    TrackerNextInput,
    TrackerPatchInput,
    TrackerPickInput,
    TrackerPlaceTaskInput,
    TrackerProjectInput,
    TrackerRejectTaskInput,
    TrackerReleaseInput,
    TrackerReopenInput,
    TrackerReorderTaskInput,
    TrackerSearchInput,
    TrackerStartDeliveryInput,
    TrackerTaskActivityInput,
    TrackerTaskResultsInput,
    TrackerTicketCountsAllInput,
    TrackerTicketCountsInput,
    TrackerTicketInput,
    TrackerUpdateTaskContentInput,
    TrackerUpdateTaskInput,
    TrackerUpdateTaskPriorityInput,
    TrackerUpdateTicketInput,
)
from stackos.operations.tracker.spec_helpers import (
    _read_spec,
    _surfaces,
    _write_spec,
)
from stackos.repositories.base import Page
from stackos.repositories.tracker.inspection_schema import TaskActivityOut, TaskResultsOut
from stackos.repositories.tracker.schema import (
    ActiveTasksOut,
    TrackerAgentStatsOut,
    TrackerBriefOut,
    TrackerChangedOut,
    TrackerDetailPageOut,
    TrackerHistoryOut,
    TrackerNextOut,
    TrackerNotificationChangesOut,
    TrackerReopenOut,
    TrackerSearchOut,
    TrackerSnapshotOut,
    TrackerStatusOut,
    TrackerTaskBoardOut,
    TrackerTaskContentOut,
    TrackerTicketCountsOut,
    TrackerVerifyOut,
)

tracker_active_tasks = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_active_tasks"
)
tracker_active_tasks_all = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_active_tasks_all"
)
tracker_agent_stats = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_agent_stats"
)
tracker_agent_stats_all = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_agent_stats_all"
)
tracker_blockers = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_blockers")
tracker_brief = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_brief")
tracker_changed = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_changed")
tracker_execute = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_execute")
tracker_get = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_get")
tracker_history = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_history")
tracker_next = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_next")
tracker_search = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_search")
tracker_status = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_status")
tracker_task_activity = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_task_activity"
)
tracker_task_results = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_task_results"
)
tracker_ticket_counts = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_ticket_counts"
)
tracker_ticket_counts_all = lazy_handler(
    "stackos.operations.tracker.read_handlers", "tracker_ticket_counts_all"
)
tracker_verify = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_verify")
tracker_why = lazy_handler("stackos.operations.tracker.read_handlers", "tracker_why")

tracker_configure_delivery = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_configure_delivery"
)
tracker_create_task = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_create_task"
)
tracker_create_ticket = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_create_ticket"
)
tracker_link_run_plan = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_link_run_plan"
)
tracker_patch = lazy_handler("stackos.operations.tracker.write_handlers", "tracker_patch")
tracker_pick = lazy_handler("stackos.operations.tracker.write_handlers", "tracker_pick")
tracker_place_task = lazy_handler("stackos.operations.tracker.write_handlers", "tracker_place_task")
tracker_reject_task = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_reject_task"
)
tracker_release = lazy_handler("stackos.operations.tracker.write_handlers", "tracker_release")
tracker_reopen = lazy_handler("stackos.operations.tracker.write_handlers", "tracker_reopen")
tracker_reorder_task = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_reorder_task"
)
tracker_start_delivery = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_start_delivery"
)
tracker_update_task = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_update_task"
)
tracker_update_task_content = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_update_task_content"
)
tracker_update_task_priority = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_update_task_priority"
)
tracker_update_ticket = lazy_handler(
    "stackos.operations.tracker.write_handlers", "tracker_update_ticket"
)

_AGENT_STATS_RESPONSE_POLICY = OperationResponsePolicy(
    default_mode="compact",
    allowed_modes=("compact", "raw"),
    ack_safe=False,
    compact_notes=(
        "Keep scope, dates, timezone, group_by, as_of, read_token, totals, every row/day/series, "
        "undated facts, delivery_trends totals/daily and all per-field/classification coverage.",
    ),
)

_TICKET_COUNTS_RESPONSE_POLICY = OperationResponsePolicy(
    default_mode="compact",
    allowed_modes=("compact", "raw"),
    ack_safe=False,
    compact_notes=("Keep scope, as_of, total_count, and all seven exact ticket status counts.",),
)


def operation_specs() -> list[OperationSpec]:
    return [
        *capacity_specs(),
        *[
            operation_spec(
                name=name,
                summary="Read in-progress and failed tasks for Home without ticket graphs.",
                input_model=model,
                output_model=ActiveTasksOut,
                handler=handler,
                mutating=False,
                grant_policy=grant,
                response_policy=OperationResponsePolicy(
                    default_mode="compact",
                    allowed_modes=("compact", "raw"),
                    ack_safe=False,
                    compact_notes=(
                        "Keep scope, project/task identities, all facts, as_of, read_token "
                        "and next_cursor.",
                    ),
                ),
                purpose=(
                    "Home shows in-progress and failed tasks, including queued and stopped work. "
                    "Stable task-ID order; page with after_id. Reuses task-index rollup and "
                    "whole-task usage with current/Last execution. No prompts or raw receipts. "
                    "Global scope is local-admin only over active projects without pending cleanup."
                ),
                examples=(OperationExample(title="Read active tasks", arguments=args),),
            )
            for name, model, handler, grant, args in (
                (
                    "tracker.activeTasks",
                    TrackerActiveTasksInput,
                    tracker_active_tasks,
                    "direct-read",
                    {"project_id": 1},
                ),
                (
                    "tracker.activeTasksAll",
                    TrackerActiveTasksAllInput,
                    tracker_active_tasks_all,
                    "local-admin-read",
                    {},
                ),
            )
        ],
        *[
            OperationSpec(
                name=name,
                summary=summary,
                input_model=model,
                output_model=WriteEnvelope[TrackerTaskBoardOut],
                handler=handler,
                surfaces=OperationSurfaces(
                    mcp=OperationSurface(enabled=True),
                    rest=OperationSurface(
                        enabled=True, browser_safe=True, path=f"/api/v1/operations/{name}/call"
                    ),
                    cli=OperationSurface(enabled=True, command=f"ops call {name}"),
                ),
                mutating=True,
                grant_policy="direct-tracker-write",
                idempotency_policy="handler",
                response_policy=OperationResponsePolicy(
                    default_mode="raw",
                    allowed_modes=("raw",),
                    ack_safe=False,
                    raw_only_reason=(
                        "Preserve task snapshot, affected keys and intent-bound retry receipt."
                    ),
                ),
                purpose=summary
                + " Does not change lifecycle, ticket priority or execution policy.",
                prerequisites=(
                    "Read tracker.get; supply the task's current status and updated_at.",
                    "Use one stable idempotency_key per intent; "
                    "refresh and use a new key after conflict.",
                ),
                returns=(
                    "Saved task, changed flag, affected keys, tracker revision and replay receipt.",
                ),
                examples=(
                    OperationExample(
                        title=summary,
                        arguments={
                            "project_id": 1,
                            "task_key": "manual-work",
                            "expected_status": "not-started",
                            "expected_updated_at": "2026-11-10T00:00:00",
                            "idempotency_key": "board-edit-1",
                            **example,
                        },
                    ),
                ),
            )
            for name, summary, model, handler, example in (
                (
                    "tracker.updateTaskPriority",
                    "Save one task priority.",
                    TrackerUpdateTaskPriorityInput,
                    tracker_update_task_priority,
                    {"priority_key": "p1"},
                ),
                (
                    "tracker.reorderTask",
                    "Move one task before or after a task in the same projected Board column.",
                    TrackerReorderTaskInput,
                    tracker_reorder_task,
                    {"anchor_task_key": "neighbor", "placement": "before"},
                ),
                (
                    "tracker.placeTask",
                    "Place eligible nonstarted work in Backlog or Todo without execution changes.",
                    TrackerPlaceTaskInput,
                    tracker_place_task,
                    {"board_column": "backlog"},
                ),
            )
        ],
        OperationSpec(
            name="tracker.configureDelivery",
            summary="Save project task delivery defaults through local-admin setup.",
            input_model=TrackerConfigureDeliveryInput,
            output_model=WriteEnvelope[dict[str, Any]],
            handler=tracker_configure_delivery,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=False),
                rest=OperationSurface(
                    enabled=True,
                    browser_safe=True,
                    path="/api/v1/operations/tracker.configureDelivery/call",
                ),
                cli=OperationSurface(enabled=False),
            ),
            mutating=True,
            grant_policy="local-admin-console-write",
            response_policy=OperationResponsePolicy(
                default_mode="raw",
                allowed_modes=("raw",),
                ack_safe=False,
                raw_only_reason="Preserve saved defaults and tracker revision for setup readback.",
            ),
            purpose=(
                "Replace TaskTracker.config_json.delivery only, preserving other tracker keys. "
                "Or supply main_agent alone to replace only typed main-agent launch choices, "
                "preserving specialist contracts and other defaults. This changes future "
                "admissions, never task snapshots or stored ticket evidence. The Agents console "
                "uses a typed role_patch with project_dir and expected_revision to merge only "
                "changed fields of delivery_agent, review_agent or main_agent. Omission preserves; "
                "null clears to inheritance. preview resolves effective choices without saving."
            ),
            prerequisites=(
                "Requires authenticated local-admin REST setup; no MCP or workflow grants.",
                "For full delivery replacement, read tracker.get raw and include all desired "
                "defaults. The main_agent-only form preserves the other fields. "
                "Role patches require an exact project-bound folder and current tracker revision; "
                "stale or foreign writes reject. Codex uses source_ref; "
                "other hosts use inline contracts. "
                "Do not store secrets in instructions or selections.",
            ),
            returns=("Saved tracker configuration and revision; inspect with tracker.get raw.",),
            examples=(
                OperationExample(
                    title="Save project agents",
                    arguments={
                        "project_id": 1,
                        "delivery": {
                            "host_key": "codex",
                            "delivery_agent": {
                                "source_ref": {
                                    "host_key": "codex",
                                    "native_name": "builder",
                                    "source_path": ".codex/agents/builder.toml",
                                },
                            },
                            "review_agent": {
                                "source_ref": {
                                    "host_key": "codex",
                                    "native_name": "reviewer",
                                    "source_path": ".codex/agents/reviewer.toml",
                                },
                            },
                        },
                    },
                ),
                OperationExample(
                    title="Patch one role from the local Agents console",
                    arguments={
                        "project_id": 1,
                        "project_dir": "/work/project",
                        "expected_revision": 7,
                        "role_patch": {
                            "role": "delivery_agent",
                            "settings": {"model": None},
                        },
                        "preview": True,
                    },
                ),
                OperationExample(
                    title="Save main-agent launch choices",
                    arguments={
                        "project_id": 1,
                        "main_agent": {"host_key": "codex", "model": "gpt-6.2-sol"},
                    },
                ),
            ),
        ),
        *[
            OperationSpec(
                name=name,
                summary=summary,
                input_model=TrackerControlDeliveryInput,
                output_model=WriteEnvelope[dict[str, Any]],
                handler=lazy_handler(
                    "stackos.operations.tracker.write_handlers",
                    "tracker_control_delivery",
                    action=action,
                ),
                surfaces=OperationSurfaces(
                    mcp=OperationSurface(enabled=True),
                    rest=OperationSurface(
                        enabled=True, browser_safe=True, path=f"/api/v1/operations/{name}/call"
                    ),
                    cli=OperationSurface(enabled=True, command=f"ops call {name}"),
                ),
                mutating=True,
                grant_policy="direct-tracker-write",
                response_policy=OperationResponsePolicy(
                    default_mode="compact",
                    allowed_modes=("compact", "raw"),
                    ack_safe=False,
                    compact_notes=("Keep the task, delivery status and resulting handoff ID.",),
                ),
                purpose=summary + " Preserve the existing task, run and ticket history.",
                prerequisites=(
                    "Authorized terminal main agent or local operator only. Read tracker.get "
                    "and use delivery.handoff_id, status and allowed_actions from the same task.",
                    "Use a fresh idempotency key per decision. Replay only the identical request. "
                    "If stale or pausing, refresh before taking further action.",
                ),
                returns=(
                    "Task key, status and handoff ID. Read tracker.get for current ownership.",
                ),
                examples=(
                    OperationExample(
                        title=summary,
                        arguments={
                            "project_id": 1,
                            "task_key": "prepared-task",
                            "expected_handoff_id": "a" * 32,
                            "expected_status": "paused" if action == "resume" else "running",
                            "reason": reason,
                            "idempotency_key": f"control-{action}-1",
                        },
                    ),
                ),
            )
            for name, action, summary, reason in (
                (
                    "tracker.pauseDelivery",
                    "pause",
                    "Pause automated delivery without aborting the task.",
                    "Check a change in scope.",
                ),
                (
                    "tracker.takeOverDelivery",
                    "take_over",
                    "Hand the task to the terminal main agent after automation stops.",
                    "Reconcile remaining work manually.",
                ),
                (
                    "tracker.resumeDelivery",
                    "resume",
                    "Return paused or manual work to the existing delivery queue after validation.",
                    "Remaining work is ready for automation.",
                ),
            )
        ],
        OperationSpec(
            name="tracker.startDelivery",
            summary=(
                "Start task delivery or explicitly recover a stopped candidate or reviewer. "
                "For incompatible_codex_effort, set agents.<role>.model_reasoning_effort "
                "to a choice from supported_efforts on this handoff."
            ),
            input_model=TrackerStartDeliveryInput,
            output_model=WriteEnvelope[dict[str, Any]],
            handler=tracker_start_delivery,
            surfaces=_surfaces("tracker.startDelivery"),
            mutating=True,
            grant_policy="direct-tracker-write",
            response_policy=OperationResponsePolicy(
                default_mode="compact",
                allowed_modes=("compact", "raw"),
                compact_notes=(
                    "Keep task, workflow scope, job, ticket, status, review_replacement and "
                    "candidate_reconciliation refs "
                    "and inspection guidance.",
                ),
            ),
            purpose=(
                "Select taskwide dependency-driven execution for prepared Todo work. "
                "Placement alone grants no execution authority; Backlog stays unscheduled. "
                "Valid running workflow handoffs and explicit retained-handoff recovery "
                "preserve their execution history. "
                "New handoffs persist bounded restart/missed-launch continuation intent. "
                "The existing queue reconsiders eligible work once, retaining exact sessions, "
                "frozen authority, capacity and process-owner fences. Historical stops, "
                "failures and uncertain surviving workers never gain automatic retry authority. "
                "Resolve generic tracker delivery defaults with task overrides by role once. "
                "Ordinary work retains independent review and up to three "
                "same-session scoped repairs. "
                "Workflow mirrors execute their frozen contracts through the run-plan owner. "
                "Explicit unsuccessful results or native failures stop the same task."
                " Only explicit operator-authorized replace_review validates a quiescent stopped "
                "ordinary review and clean exact delivered candidate, then launches review only. "
                "It preserves delivery, retired review/session/attempts "
                "and consumed repair allowance. "
                "Ordinary rehandoff never implicitly replaces a reviewer."
                " Explicit reconcile_candidate corrects mistaken Git enrollment for one "
                "stopped archive delivery, pinning its retained receipt, native sessions, "
                "attempt and repair count. It verifies source/build archive hashes and "
                "live file inventories, then resumes the same independent reviewer. "
                "It never accepts work or resets repair allowance."
            ),
            prerequisites=(
                "Only the local daemon administrator can request claim_workflow_step for "
                "an unattended tracked-delivery plan through REST. The normal step claim "
                "checks and project and directory ownership still apply.",
                "Prepare self-contained tickets and dependencies in an existing working directory. "
                "The canonical directory is retained through rehandoff; queued/running task "
                "writers cannot share it. Distinct directories may execute concurrently within "
                "each project's independent saved task limit, including worktrees sharing "
                "Git metadata. "
                "Lowering a limit only delays new admission; admitted work continues unchanged. "
                "Git is optional; supplied commit_sha requires clean matching HEAD. "
                "Archive candidates instead pin source/build archives and live inventories; "
                "backend_commit_sha is prerequisite context, not deliverable identity. "
                "Source-change and repair commit obligations come from project guidance.",
                "New assignments start fresh. Independent review never inherits delivery "
                "history. Retained-session recovery requires the original native identity "
                "and never falls back to fresh execution after missing identity, denial, "
                "partial execution or failed resume.",
                "Optional task-only mcp_config_ref supplies an absolute outside-Git TOML path "
                "and SHA256. Selected Codex validates the same bytes and applies only existing "
                "stdio server args/cwd/non-secret env leaves through native -c overrides; "
                "Executables and auth stay unchanged. Other hosts reject before queueing. "
                "Only the canonical reference/digest is saved; omission on rehandoff retains it "
                "and changed identity rejects. Missing/changed fragments stop before launch. "
                "Prepare and verify actual per-tree tool bindings; --cd alone is insufficient.",
                "For a workflow task, supply run_plan_id and step_id for its running step; "
                "this is entry context, not a traversal limit. The daemon retains the bound "
                "controller run internally and claims/records mirrors through RunPlanRepository.",
                "agents maps safe declared role keys to exact source_ref selections. Fresh Codex "
                "admission requires sources in the bound workspace; unsupported native settings "
                "reject. Non-Codex hosts keep inline contracts. agent_assignments maps canonical "
                "ticket keys to selected roles, overriding frozen step metadata; otherwise use "
                "the unique applicable declared role. Ambiguity requires selection. Ordinary "
                "tickets require a separate reviewer. No workflow/step-name routing.",
                "Supply the project directory. Role fields may be omitted when saved in "
                "TaskTracker.config_json.delivery through local-admin tracker.configureDelivery. "
                "Task choices merge by role into one execution snapshot. An explicit handoff "
                "after complete/stopped execution resolves a new snapshot; queued/running work "
                "keeps its snapshot. Prior ticket receipts, sessions and repair allowance survive. "
                "No "
                "required .codex folder. Resolved names and instructions must be complete. "
                "Optional per-role host_key, "
                "model, provider and profile use the host_mcp capability catalog. "
                "Without defaults, omitted host/model keeps the Codex/inherited-model path. "
                "A retained Codex session accepts an explicit task effort only if it "
                "inherited host effort and the role, source, model and provider match. "
                "Saved changes alone leave the session frozen. "
                "Codex, Claude Code and Grok retain native review controls; Antigravity "
                "reviews with normal native permissions and review-only behavioral instructions. "
                "Claude Desktop and Hermes cannot run managed tasks. "
                "Unsupported choices fail without fallback.",
            ),
            returns=(
                "Returns task/job/status refs. Inspect tracker.get response_mode=raw for progress.",
                "The existing daemon scheduler owns execution; jobs do not survive daemon restart.",
                "Agents return status success/repair/blocked/failed, summary, outputs as a "
                "JSON-encoded object and nonactionable followups. Frozen outputs are validated by "
                "the run-plan owner. Mirror repair stops. No automatic replacement tasks.",
            ),
            examples=(
                OperationExample(
                    title="Reconcile a stopped archive candidate and resume its reviewer",
                    arguments={
                        "project_id": 1,
                        "task_key": "standalone-page",
                        "project_dir": "/work/project",
                        "reconcile_candidate": {
                            "ticket_key": "page",
                            "expected_attempt": 2,
                            "expected_repair_count": 1,
                            "expected_delivery_thread_id": "retained-delivery-thread",
                            "expected_review_thread_id": "retained-review-thread",
                            "expected_backend_commit_sha": "a" * 40,
                            "expected_delivery_receipt_digest": "b" * 64,
                            "candidate": {
                                "kind": "archives",
                                "source": {
                                    "path": "proof/source.tar.gz",
                                    "sha256": "c" * 64,
                                    "root": "page",
                                    "exclude": ["dist", "node_modules"],
                                },
                                "build": {
                                    "path": "proof/build.tar.gz",
                                    "sha256": "d" * 64,
                                    "root": "page/dist",
                                    "exclude": [],
                                },
                            },
                            "reason": "Retained commit identifies a backend prerequisite.",
                        },
                    },
                ),
                OperationExample(
                    title="Use saved project defaults with a task reviewer override",
                    arguments={
                        "project_id": 1,
                        "task_key": "feature",
                        "project_dir": "/work/project",
                        "review_agent": {
                            "host_key": "antigravity",
                            "model": "gemini-3.8-flash-high",
                        },
                    },
                ),
                OperationExample(
                    title="Execute a workflow task from its running entry step",
                    arguments={
                        "project_id": 1,
                        "task_key": "workflow-12",
                        "run_plan_id": 12,
                        "step_id": "verify-delivery",
                        "project_dir": "/work/project",
                        "delivery_agent": {
                            "source_ref": {
                                "host_key": "codex",
                                "native_name": "builder",
                                "source_path": ".codex/agents/builder.toml",
                            },
                        },
                        "review_agent": {
                            "source_ref": {
                                "host_key": "codex",
                                "native_name": "reviewer",
                                "source_path": ".codex/agents/reviewer.toml",
                            },
                        },
                    },
                ),
                OperationExample(
                    title="Start a prepared task with project agents",
                    arguments={
                        "project_id": 1,
                        "task_key": "feature",
                        "project_dir": "/work/project",
                        "delivery_agent": {
                            "name": "builder",
                            "instructions": "Implement and verify the ticket acceptance criteria.",
                            "host_key": "claude-code",
                            "model": "claude-sonnet-5-6",
                        },
                        "review_agent": {
                            "source_ref": {
                                "host_key": "codex",
                                "native_name": "reviewer",
                                "source_path": ".codex/agents/reviewer.toml",
                            },
                            "host_key": "codex",
                            "model": "gpt-6.2-sol",
                        },
                    },
                ),
            ),
        ),
        operation_spec(
            name="tracker.agentStats",
            summary=(
                "Read recorded agent launch attempts, reported usage and reviewer rejects "
                "for one project."
            ),
            input_model=TrackerAgentStatsInput,
            output_model=TrackerAgentStatsOut,
            handler=tracker_agent_stats,
            mutating=False,
            grant_policy="direct-read",
            response_policy=_AGENT_STATS_RESPONSE_POLICY,
            purpose=(
                "Read reset-aware deduplicated invocation facts. Group by agent, model "
                "or agent_model. Prefer exact unambiguous native model observation; use recorded "
                "launch selection only when observation is absent. Ambiguous, malformed or "
                "mismatched observations stay unknown. model_basis reports observed, selected "
                "or mixed provenance; requested selection remains separate. "
                "Optional inclusive dates (at most 366 days) and IANA timezone "
                "scope totals/rows/daily identically; undated receipts are disclosed separately. "
                "Cache read is included in Input; reasoning in Output. "
                "Missing fields stay explicit. delivery_trends shares the scope/date range: "
                "first completions, first-review acceptance, changes requested, stops and "
                "summed task work time, with independent source-time buckets and coverage."
            ),
            examples=(
                OperationExample(title="Read project agent activity", arguments={"project_id": 1}),
                OperationExample(
                    title="Read dated agent activity",
                    arguments={
                        "project_id": 1,
                        "group_by": "agent",
                        "start_date": "2026-11-01",
                        "end_date": "2026-11-07",
                        "timezone": "America/Los_Angeles",
                    },
                ),
            ),
        ),
        operation_spec(
            name="tracker.agentStatsAll",
            summary="Read recorded agent activity across active, archived or all projects.",
            input_model=TrackerAgentStatsAllInput,
            output_model=TrackerAgentStatsOut,
            handler=tracker_agent_stats_all,
            mutating=False,
            grant_policy="local-admin-read",
            response_policy=_AGENT_STATS_RESPONSE_POLICY,
            purpose=(
                "Local-console read over the same reset-aware dated projection. Agent identity "
                "stays project-scoped; explicit Model grouping combines visible projects. "
                "Prefer exact unambiguous native model observation; use recorded launch "
                "selection only when observation is absent. Ambiguous, malformed or mismatched "
                "observations stay unknown. model_basis reports observed, selected or mixed "
                "provenance; requested selection remains separate. "
                "No role/host splitting. Includes the same six shared delivery_trends."
            ),
            examples=(
                OperationExample(
                    title="Read active project activity", arguments={"is_active": True}
                ),
                OperationExample(
                    title="Read archived project activity", arguments={"is_active": False}
                ),
                OperationExample(title="Read all project activity", arguments={"is_active": None}),
                OperationExample(
                    title="Compare recorded model attribution across visible projects",
                    arguments={
                        "is_active": True,
                        "group_by": "model",
                        "start_date": "2026-11-01",
                        "end_date": "2026-11-07",
                        "timezone": "America/Los_Angeles",
                    },
                ),
            ),
        ),
        operation_spec(
            name="tracker.ticketCounts",
            summary="Read exact current ticket-status counts in the project's default tracker.",
            input_model=TrackerTicketCountsInput,
            output_model=TrackerTicketCountsOut,
            handler=tracker_ticket_counts,
            mutating=False,
            grant_policy="direct-read",
            response_policy=_TICKET_COUNTS_RESPONSE_POLICY,
            purpose=(
                "Read a payload-free current snapshot; includes group and workflow tickets once."
            ),
            examples=(
                OperationExample(title="Count project tickets", arguments={"project_id": 1}),
            ),
        ),
        operation_spec(
            name="tracker.ticketCountsAll",
            summary="Read current ticket-status totals across active, archived, or all projects.",
            input_model=TrackerTicketCountsAllInput,
            output_model=TrackerTicketCountsOut,
            handler=tracker_ticket_counts_all,
            mutating=False,
            grant_policy="local-admin-read",
            response_policy=_TICKET_COUNTS_RESPONSE_POLICY,
            purpose=(
                "Local-console snapshot across default trackers; not history or agent liveness."
            ),
            examples=(
                OperationExample(
                    title="Count active-project tickets", arguments={"is_active": True}
                ),
            ),
        ),
        _read_spec(
            name="tracker.status",
            summary="Summarize project tracker counts, ready work, blockers, and revision.",
            input_model=TrackerProjectInput,
            output_model=TrackerStatusOut | dict[str, Any],
            handler=tracker_status,
            purpose="Use this as the cheapest tracker health and progress check.",
            examples=(OperationExample(title="Get tracker status", arguments={"project_id": 1}),),
        ),
        _read_spec(
            name="tracker.get",
            summary=(
                "Fetch a task index or filtered tasks, tickets, relations, and graph projection."
            ),
            input_model=TrackerGetInput,
            output_model=TrackerSnapshotOut | TrackerDetailPageOut,
            handler=tracker_get,
            purpose=(
                "Use this for UI rendering, list review by task/ticket ids, or when "
                "the agent needs a bounded project work map. Use task_index_only for a "
                "complete operator task selector before loading one focused graph. "
                "Task agent_stats always cover all own ticket receipts; ticket agent_stats "
                "cover only that ticket. "
                "Nullable active_execution comes from actual host-call lifetime for "
                "task-index, ticket and detail reads, never persisted status. "
                "Work agent_stats.samples retain up to 120 cumulative measured points; "
                "agent_stats.last_execution is the latest recorded actual identity, "
                "independent of current activity. "
                "work_duration is the union of recorded invocation intervals across all own "
                "tickets for tasks, or one ticket's receipts. It preserves nullable total_seconds, "
                "observed_at, endpoint_at, exact owned live identities and complete/partial/"
                "unavailable coverage; lifecycle timestamps and token silence are never "
                "substitutes. "
                "Compact responses preserve metrics and their usage/classification coverage."
                " Explicit projection=ui returns complete lightweight task/filter/count facts "
                "without primary context/evidence. Supply metric_demand with up to 200 exact "
                "task/ticket keys including any caller overscan; empty demand computes no metrics. "
                "Unrequested metrics are null, not zero or Live. Use task_index_only with "
                "include_graph=false for discovery. UI graphs require task_key. "
                "For a full-projection workflow graph use run_plan_id and include_graph=true "
                "without paging. Inspect scope_complete and warnings. Read selected ticket_keys "
                "in raw mode for dependency types. "
                "Full/default and raw agent inspection retain complete primary contracts. "
                "For inventory use page_size=20 (1-50), include_graph=false, projection=full. "
                "task_index_only pages tasks, or task_key pages that task's tickets. Follow "
                "page.next_cursor with the same query; a changed revision requires restarting. "
                "scope_complete describes this response, not accumulated pages. Compact usage "
                "retains totals/coverage and omits samples with exact usage_detail read hints. "
                "For an oversized record use exact task_key plus either task_index_only=true "
                "or one ticket_keys entry, and detail_field naming a top-level field. Reassemble "
                "content_part UTF-8 bytes. Pass next_offset_bytes as detail_offset_bytes and "
                "sha256 as detail_sha256. Verify the final byte count and hash."
            ),
            examples=(
                OperationExample(
                    title="Discover all tasks and measure only demanded cards",
                    arguments={
                        "project_id": 1,
                        "projection": "ui",
                        "task_index_only": True,
                        "include_graph": False,
                        "metric_demand": {"task_keys": ["core-tracker"]},
                        "response_mode": "raw",
                    },
                ),
                OperationExample(
                    title="Page the agent task inventory",
                    arguments={
                        "project_id": 1,
                        "task_index_only": True,
                        "include_graph": False,
                        "page_size": 20,
                        "response_mode": "compact",
                    },
                ),
                OperationExample(
                    title="Page aggregate summaries for open tasks",
                    arguments={
                        "project_id": 1,
                        "task_index_only": True,
                        "task_statuses": ["not-started", "in-progress"],
                        "include_graph": False,
                        "page_size": 20,
                        "response_mode": "compact",
                    },
                ),
                OperationExample(
                    title="Review selected tickets under one task",
                    arguments={
                        "project_id": 1,
                        "task_key": "core-tracker",
                        "ticket_keys": ["core-tracker-schema", "core-tracker-ui"],
                        "include_graph": False,
                    },
                ),
                OperationExample(
                    title="Fetch workflow-filtered tracker graph",
                    arguments={
                        "project_id": 1,
                        "workflow_key": "core.review",
                        "include_graph": True,
                    },
                ),
            ),
        ),
        _read_spec(
            name="tracker.next",
            summary="List ready tickets ranked by priority and dependency state.",
            input_model=TrackerNextInput,
            output_model=TrackerNextOut | dict[str, Any],
            handler=tracker_next,
            purpose="Use this before picking work so the agent does not invent the next ticket.",
            examples=(OperationExample(title="List next work", arguments={"project_id": 1}),),
        ),
        _read_spec(
            name="tracker.blockers",
            summary="List open tickets blocked by explicit blockers or incomplete dependencies.",
            input_model=TrackerProjectInput,
            output_model=TrackerNextOut | dict[str, Any],
            handler=tracker_blockers,
            purpose="Use this to triage stuck project work.",
            examples=(
                OperationExample(
                    title="List blocked tracker work",
                    arguments={"project_id": 1, "response_mode": "compact"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.brief",
            summary="Get one ticket with task, dependency, dependent, reference, and link context.",
            input_model=TrackerTicketInput,
            output_model=TrackerBriefOut | dict[str, Any],
            handler=tracker_brief,
            purpose=(
                "Use ticket_key from tracker.get. Select response_mode=raw for complete "
                "assignment and evidence before working the ticket."
            ),
            examples=(
                OperationExample(
                    title="Inspect a ticket and its dependencies",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "workflow-7-deliver",
                        "response_mode": "compact",
                    },
                ),
                OperationExample(
                    title="Read a complete ticket before execution",
                    arguments={"project_id": 1, "ticket_key": "work-1", "response_mode": "raw"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.why",
            summary="Explain why a ticket exists by returning its linked task and provenance.",
            input_model=TrackerTicketInput,
            output_model=TrackerBriefOut | dict[str, Any],
            handler=tracker_why,
            purpose="Use this when the agent or operator needs provenance and dependency context.",
            examples=(
                OperationExample(
                    title="Explain ticket provenance",
                    arguments={"project_id": 1, "ticket_key": "workflow-7-deliver"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.execute",
            summary="Return the ticket execution brief without changing state.",
            input_model=TrackerTicketInput,
            output_model=TrackerBriefOut | dict[str, Any],
            handler=tracker_execute,
            purpose=(
                "Use this as the llm-tracker-style execution context before "
                "making code/tool changes."
            ),
            examples=(
                OperationExample(
                    title="Fetch execution context",
                    arguments={"project_id": 1, "ticket_key": "manual-comms-send"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.verify",
            summary="Check whether a ticket is verification-ready and what remains.",
            input_model=TrackerTicketInput,
            output_model=TrackerVerifyOut | dict[str, Any],
            handler=tracker_verify,
            purpose=(
                "Check readiness before completion or signoff. Resolve blockers and failed "
                "checks, including independent-review for executable children of steps "
                "with require_child_review. A ready result does not grant acceptance authority."
            ),
            examples=(
                OperationExample(
                    title="Check completion readiness",
                    arguments={"project_id": 1, "ticket_key": "manual-comms-send"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.history",
            summary="Read append-only tracker revisions.",
            input_model=TrackerHistoryInput,
            output_model=Page[TrackerHistoryOut] | dict[str, Any],
            handler=tracker_history,
            purpose="Use this for audit and context recovery across prior runs.",
            examples=(
                OperationExample(
                    title="Read recent tracker history",
                    arguments={"project_id": 1, "limit": 20, "response_mode": "compact"},
                ),
            ),
        ),
        _read_spec(
            name="tracker.taskActivity",
            summary="Read persisted task-scoped history with stable cursor paging.",
            input_model=TrackerTaskActivityInput,
            output_model=TaskActivityOut,
            handler=tracker_task_activity,
            purpose=(
                "Inspect linked events and structured delivery lifecycle revisions. "
                "Coverage is not a complete internal audit; reads never write history."
            ),
            examples=(
                OperationExample(
                    title="Read older task history",
                    arguments={"project_id": 1, "task_key": "manual-work", "limit": 50},
                ),
            ),
        ),
        _read_spec(
            name="tracker.taskResults",
            summary="Read canonical results associated through explicit task provenance.",
            input_model=TrackerTaskResultsInput,
            output_model=TaskResultsOut,
            handler=tracker_task_results,
            purpose=(
                "Open shared Library details using canonical source identities and every explicit "
                "association reason. Historical execution contexts are included; "
                "association does not imply approval."
            ),
            examples=(
                OperationExample(
                    title="Read task files",
                    arguments={
                        "project_id": 1,
                        "task_key": "manual-work",
                        "source_kind": "artifact",
                    },
                ),
            ),
        ),
        _read_spec(
            name="tracker.changed",
            summary="Read tracker changes. Pass next_cursor as since_rev until exhausted, "
            "then retain current_rev.",
            input_model=TrackerChangedInput,
            output_model=TrackerChangedOut | TrackerNotificationChangesOut | dict[str, Any],
            handler=tracker_changed,
            purpose=(
                "Use this for efficient context refresh without reloading the whole tracker. "
                "projection=notifications returns a bounded scalar transition page; omit "
                "since_rev for a quiet baseline, then page with next_cursor and retain "
                "current_rev. It excludes prompts, reasons and raw outputs."
            ),
            examples=(
                OperationExample(
                    title="Refresh from a known revision",
                    arguments={"project_id": 1, "since_rev": 120, "limit": 50},
                ),
            ),
        ),
        _read_spec(
            name="tracker.search",
            summary="Search project tracker tasks and tickets.",
            input_model=TrackerSearchInput,
            output_model=TrackerSearchOut | dict[str, Any],
            handler=tracker_search,
            purpose="Use this when the agent has a keyword but not a task/ticket key.",
            examples=(
                OperationExample(
                    title="Find a task or ticket by phrase",
                    arguments={
                        "project_id": 1,
                        "query": "telegram reply",
                        "response_mode": "compact",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.createTask",
            summary="Create one durable project task.",
            input_model=TrackerCreateTaskInput,
            handler=tracker_create_task,
            purpose="Use this when an agent/human has a work objective that can own tickets.",
            examples=(
                OperationExample(
                    title="Create an implementation task",
                    arguments={
                        "project_id": 1,
                        "key": "manual-comms",
                        "title": "Manual communications polish",
                        "goal": "Tighten agent-facing communication flows.",
                        "status": "in-progress",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.createTicket",
            summary="Preview or create one ticket or a ticket list under a task.",
            input_model=TrackerCreateTicketInput,
            handler=tracker_create_ticket,
            purpose=(
                "Use this to split a task into clear executable units and dependencies. "
                "Set dry_run=true to validate one ticket or a tickets_json list without "
                "changing tracker state. For workflow execution, pass run_plan_id and step_id "
                "so StackOS attaches the work to the mirrored workflow step without "
                "requiring generated tracker keys. Pass both fields together or omit "
                "both. If only one is known, fetch tracker.brief, tracker.get, or "
                "runPlan.get before retrying. Attachment does not add dependency edges. "
                "Pass dependency_keys on the single ticket or on each applicable list item. "
                "Only lists accept top-level dependencies_json. To add a new prerequisite to "
                "an existing ticket, create it first and then preview tracker.updateTicket "
                "with patch_json.add_dependency_keys on the existing ticket. "
                "Workflow-backed tasks use the run-plan step tickets as the "
                "single execution spine, so child tickets must attach to one step and "
                "the graph should have exactly one root workflow step ticket. "
                "For require_child_review in the step's frozen policy_refs_json, create "
                "executable children open with nonblank definition_of_done_json criteria."
            ),
            examples=(
                OperationExample(
                    title="Dry-run a ticket list",
                    arguments={
                        "project_id": 1,
                        "task_key": "core-tracker",
                        "tickets_json": [
                            {"key": "core-tracker-schema", "title": "Add tracker schema"},
                            {
                                "key": "core-tracker-ui",
                                "title": "Expose tracker UI",
                                "dependency_keys": ["core-tracker-schema"],
                            },
                        ],
                        "dry_run": True,
                    },
                ),
                OperationExample(
                    title="Create a ticket under a workflow step",
                    arguments={
                        "project_id": 1,
                        "run_plan_id": 42,
                        "step_id": "deliver",
                        "key": "fix-media-handoff",
                        "title": "Forward source media in the canonical handoff",
                        "dependency_keys": ["workflow-42-deliver"],
                    },
                ),
                OperationExample(
                    title="Preview a single ticket with a prerequisite",
                    arguments={
                        "project_id": 1,
                        "task_key": "core-tracker",
                        "key": "core-tracker-ui",
                        "title": "Expose tracker UI",
                        "dependency_keys": ["core-tracker-schema"],
                        "dry_run": True,
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.updateTask",
            summary="Update one task using an explicit patch.",
            input_model=TrackerUpdateTaskInput,
            handler=tracker_update_task,
            purpose="Use this for task status, ownership, lane, priority, and metadata updates.",
            examples=(
                OperationExample(
                    title="Mark a task ready for review",
                    arguments={
                        "project_id": 1,
                        "task_key": "manual-comms",
                        "patch_json": {
                            "status": "in-progress",
                            "lane_key": "review",
                        },
                    },
                ),
            ),
        ),
        OperationSpec(
            name="tracker.updateTaskContent",
            summary="Save a task description or append operator input without changing execution.",
            input_model=TrackerUpdateTaskContentInput,
            output_model=WriteEnvelope[TrackerTaskContentOut],
            handler=tracker_update_task_content,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=False),
                rest=OperationSurface(
                    enabled=True,
                    browser_safe=True,
                    path="/api/v1/operations/tracker.updateTaskContent/call",
                ),
                cli=OperationSurface(enabled=True, command="ops call tracker.updateTaskContent"),
            ),
            mutating=True,
            grant_policy="local-admin-console-write",
            idempotency_policy="handler",
            response_policy=OperationResponsePolicy(
                default_mode="raw",
                allowed_modes=("raw",),
                ack_safe=False,
                raw_only_reason="Preserve saved content, input receipt and concurrency timestamp.",
            ),
            purpose=(
                "Human task-description correction and append-only additional input. "
                "This never changes lifecycle, workflow fields, tickets, dependencies or execution."
            ),
            prerequisites=(
                "Read the task with tracker.get response_mode=raw and use its updated_at.",
                "Use one stable idempotency_key per submission; refresh after a conflict.",
            ),
            returns=(
                "Saved task, tracker revision, appended input and intent-bound retry receipt.",
            ),
            examples=(
                OperationExample(
                    title="Add operator context to an existing task",
                    arguments={
                        "project_id": 1,
                        "task_key": "workflow-42",
                        "expected_updated_at": "2026-10-28T12:00:00",
                        "idempotency_key": "work-input-42-1",
                        "additional_input": "Also verify the narrow layout.",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.rejectTask",
            summary="Reject a tracker task or run-plan mirror and cascade child tickets.",
            input_model=TrackerRejectTaskInput,
            handler=tracker_reject_task,
            purpose=(
                "Use this when the operator rejects or aborts a task/run. "
                "The task becomes aborted with explicit rejection evidence; every child "
                "ticket closes as aborted with rejection outcome and metadata so there is "
                "one clear terminal state. Workflow-backed rejection applies only before "
                "the run plan completes or fails; completed/failed run plans remain "
                "canonical and should get follow-up tracker work instead. "
                "Rejection stops managed delivery. If cancellation reports stop_unconfirmed, "
                "read tracker.get before retrying. The abort may already be committed and "
                "the working directory remains protected until the worker retires."
            ),
            examples=(
                OperationExample(
                    title="Reject a workflow task by run plan",
                    arguments={
                        "project_id": 1,
                        "run_plan_id": 10,
                        "reason": "Operator parked this support investigation.",
                        "actor": "codex",
                    },
                ),
                OperationExample(
                    title="Reject a manual tracker task",
                    arguments={
                        "project_id": 1,
                        "task_key": "manual-comms",
                        "reason": "No longer needed after product decision.",
                        "actor": "codex",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.reopen",
            summary="Reopen a tracker task or workflow run plan with one command.",
            input_model=TrackerReopenInput,
            output_model=WriteEnvelope[TrackerReopenOut],
            handler=tracker_reopen,
            purpose=(
                "Use this when more work is discovered after a task or workflow was "
                "closed. StackOS resolves whether the target is a plain tracker task "
                "or a mirrored workflow run plan, then reopens the canonical lifecycle "
                "state in one operation. Returns safe run/reset-step references, "
                "without a controller token; controller callers use runPlan.start/reopen."
            ),
            examples=(
                OperationExample(
                    title="Reopen a workflow task",
                    arguments={
                        "project_id": 2,
                        "task_key": "workflow-27",
                        "reason": "More form follow-up work was found after closeout.",
                        "actor": "codex",
                    },
                ),
                OperationExample(
                    title="Reopen a manual task",
                    arguments={
                        "project_id": 1,
                        "task_key": "manual-comms",
                        "reason": "A new requirement was identified.",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.updateTicket",
            summary="Update one ticket or apply a list of atomic ticket patches.",
            input_model=TrackerUpdateTicketInput,
            handler=tracker_update_ticket,
            purpose=(
                "Use this for ticket status, assignee, blockers, outcome, evidence, and "
                "dependencies. Resolve explicit blockers in a separate update before completion. "
                "For require_child_review, terminal main merges context_json.review_basis "
                "(author, candidate_revision, contract_revision) before independent review. "
                "Merge actual approval into completion_evidence_json.independent_review with "
                "ticket_key, exact basis, distinct reviewer, decision=approved and checks in "
                "definition_of_done_json order. Each current check needs the exact criterion, "
                "status=passed, executed=true, environment and nonempty evidence_refs. "
                "Preserve other fields. Reopen before revising accepted work. Scope edits "
                "require fresh review. Only the runner supplies automatic acceptance. "
                "Check tracker.verify before completion. "
                "Pass updates_json when several tickets need independent "
                "patch-only updates by ticket_key or ticket_id. For dependency changes, "
                "prefer add_dependency_keys/remove_dependency_keys unless replacing the "
                "whole dependency list. Add dry_run=true to validate the exact patch "
                "and preview dependency diffs without writing. Preview and apply share "
                "transition and workflow-mirror guards; list previews account for prior "
                "successful items and retain per-item apply outcomes. Update-list errors "
                "include structured repair context in results[].error_data. Scoped proof "
                "recovery may explicitly set context_json.correction.work_intent=evidence_only "
                "with candidate_commit_sha and target_attempt; preserve existing context, "
                "sessions, history and repair_count. Source repair remains conservative. "
                "Main-owned metadata_json.delivery_scope can exclude skipped/aborted work "
                "from its exact same-task parent's containment with disposition=excluded, "
                "parent_ticket_key, reason and source_ref; deferred also requires "
                "resume_owner_ref and resume_condition. This never satisfies blocks edges "
                "or grants authority. Clear the marker to reinstate the obligation; "
                "reactivation/reparenting clears a retained marker."
            ),
            examples=(
                OperationExample(
                    title="Record an explicit deferred child scope decision",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "optional-followup",
                        "patch_json": {
                            "status": "deferred",
                            "metadata_json": {
                                "delivery_scope": {
                                    "disposition": "excluded",
                                    "parent_ticket_key": "workflow-1-verify-delivery",
                                    "reason": "Operator moved this optional work to a later scope",
                                    "source_ref": "operator-decision:scope-2",
                                    "resume_owner_ref": "team:main",
                                    "resume_condition": "Operator admits the later scope",
                                }
                            },
                        },
                        "dry_run": True,
                    },
                ),
                OperationExample(
                    title="Admit evidence-only work for one exact candidate and attempt",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "core-tracker-ui",
                        "patch_json": {
                            "context_json": {
                                "correction": {
                                    "work_intent": "evidence_only",
                                    "candidate_commit_sha": "a" * 40,
                                    "target_attempt": 4,
                                    "source_ticket": "integration-check",
                                    "required_outcome": "Collect missing interaction proof",
                                }
                            }
                        },
                    },
                ),
                OperationExample(
                    title="Patch a ticket list with safe dependency edits",
                    arguments={
                        "project_id": 1,
                        "updates_json": [
                            {
                                "ticket_key": "core-tracker-schema",
                                "patch_json": {"status": "complete"},
                            },
                            {
                                "ticket_key": "core-tracker-ui",
                                "patch_json": {
                                    "assignee": "codex",
                                    "add_dependency_keys": ["core-tracker-api"],
                                    "remove_dependency_keys": ["core-tracker-schema"],
                                },
                            },
                        ],
                    },
                ),
                OperationExample(
                    title="Preview dependency changes before applying",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "core-tracker-ui",
                        "patch_json": {
                            "add_dependency_keys": ["core-tracker-api"],
                            "remove_dependency_keys": ["core-tracker-schema"],
                        },
                        "dry_run": True,
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.patch",
            summary="Apply a small multi-entity task/ticket patch.",
            input_model=TrackerPatchInput,
            handler=tracker_patch,
            purpose="Use this when several tracker updates are part of one agent decision.",
            examples=(
                OperationExample(
                    title="Patch task and ticket state together",
                    arguments={
                        "project_id": 1,
                        "patch_json": {
                            "tasks": {"manual-comms": {"lane_key": "delivery"}},
                            "tickets": {"manual-comms-send": {"status": "in-progress"}},
                        },
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.pick",
            summary="Claim a ready ticket or one explicit ticket for an assignee.",
            input_model=TrackerPickInput,
            handler=tracker_pick,
            purpose="Use this before work starts so ownership and in-progress state are recorded.",
            examples=(
                OperationExample(
                    title="Claim one ready ticket",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "manual-comms-send",
                        "assignee": "codex",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.release",
            summary="Release one ticket's assignee without changing its status.",
            input_model=TrackerReleaseInput,
            handler=tracker_release,
            purpose="Use this when an agent stops owning a ticket.",
            examples=(
                OperationExample(
                    title="Release a claimed ticket",
                    arguments={
                        "project_id": 1,
                        "ticket_key": "manual-comms-send",
                    },
                ),
            ),
        ),
        _write_spec(
            name="tracker.linkRunPlan",
            summary="Link an existing task to a run plan.",
            input_model=TrackerLinkRunPlanInput,
            handler=tracker_link_run_plan,
            purpose=(
                "Use this when a manually created task should point at workflow execution state."
            ),
            examples=(
                OperationExample(
                    title="Link a manual task to workflow execution",
                    arguments={
                        "project_id": 1,
                        "task_key": "manual-comms",
                        "run_plan_id": 12,
                    },
                ),
            ),
        ),
    ]


__all__ = [
    "operation_specs",
]
