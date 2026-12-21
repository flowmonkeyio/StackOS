# mypy: disable-error-code=attr-defined
"""Tracker graph projection and graph advisory warnings."""

from __future__ import annotations

from sqlmodel import col, select

from stackos.db.models import (
    TrackerItemStatus,
    TrackerLinkKind,
    TrackerSourceKind,
    TrackerTicket,
    TrackerTicketKind,
)
from stackos.repositories.tracker.schema import (
    TrackerDependencyOut,
    TrackerGraphEdgeOut,
    TrackerGraphNodeOut,
    TrackerGraphOut,
    TrackerLinkOut,
    TrackerTaskOut,
    TrackerTicketOut,
)
from stackos.repositories.tracker.utils import (
    ACTIVATES_DEPENDENCY_TYPE,
    _is_closed_tracker_scope,
    _is_terminal_tracker_status,
)
from stackos.repositories.tracker.workflow_graph_analysis import (
    bypassing_workflow_gate_children,
    dependency_path_exists,
    is_excluded_child,
    is_workflow_gate_child,
    terminal_workflow_children,
    workflow_scope_paths,
)


class TrackerGraphMixin:
    """Tracker graph projection and graph advisory warnings."""

    def _graph_out(
        self,
        tasks: list[TrackerTaskOut],
        tickets: list[TrackerTicketOut],
        dependencies: list[TrackerDependencyOut],
        links: list[TrackerLinkOut],
        *,
        summary: bool = False,
    ) -> TrackerGraphOut:
        nodes: list[TrackerGraphNodeOut] = []
        edges: list[TrackerGraphEdgeOut] = []
        task_node_ids: set[str] = set()
        ticket_node_ids: set[str] = set()
        for task in tasks:
            node_id = f"task:{task.key}"
            task_node_ids.add(node_id)
            nodes.append(
                TrackerGraphNodeOut(
                    id=node_id,
                    type="task",
                    label=task.title,
                    status=task.status.value,
                    lane_key=task.lane_key,
                    priority_key=task.priority_key,
                    data={"key": task.key, "item_id": task.id}
                    if summary
                    else task.model_dump(mode="json"),
                )
            )
        for ticket in tickets:
            node_id = f"ticket:{ticket.key}"
            ticket_node_ids.add(node_id)
            task_node = f"task:{ticket.task_key}"
            nodes.append(
                TrackerGraphNodeOut(
                    id=node_id,
                    type="group" if ticket.kind == TrackerTicketKind.GROUP else "ticket",
                    parent_id=task_node if task_node in task_node_ids else None,
                    label=ticket.title,
                    status=ticket.status.value,
                    lane_key=ticket.lane_key,
                    priority_key=ticket.priority_key,
                    data={"key": ticket.key, "item_id": ticket.id}
                    if summary
                    else ticket.model_dump(mode="json"),
                )
            )
            if task_node in task_node_ids:
                edges.append(
                    TrackerGraphEdgeOut(
                        id=f"contains:{ticket.task_key}:{ticket.key}",
                        type="contains",
                        source=task_node,
                        target=node_id,
                    )
                )
        for dependency in dependencies:
            source = f"ticket:{dependency.depends_on_ticket_key}"
            target = f"ticket:{dependency.ticket_key}"
            if source in ticket_node_ids and target in ticket_node_ids:
                edges.append(
                    TrackerGraphEdgeOut(
                        id=f"dependency:{dependency.depends_on_ticket_key}:{dependency.ticket_key}",
                        type="dependency",
                        source=source,
                        target=target,
                        label=dependency.dependency_type,
                        data={"dependency_id": dependency.id},
                    )
                )
        for link in links:
            if link.ticket_id is None and link.task_id is None:
                continue
            if link.link_kind in {TrackerLinkKind.RUN_PLAN, TrackerLinkKind.RUN_PLAN_STEP}:
                continue
            link_target: str | None = None
            if link.ticket_id is not None:
                linked_ticket = next((item for item in tickets if item.id == link.ticket_id), None)
                link_target = f"ticket:{linked_ticket.key}" if linked_ticket is not None else None
            if link_target is None and link.task_id is not None:
                linked_task = next((item for item in tasks if item.id == link.task_id), None)
                link_target = f"task:{linked_task.key}" if linked_task is not None else None
            if link_target is not None:
                source = f"link:{link.id}"
                nodes.append(
                    TrackerGraphNodeOut(
                        id=source,
                        type="ticket",
                        label=link.title or link.ref or link.link_kind.value,
                        status="link",
                        lane_key="external",
                        priority_key="p3",
                        data={"item_id": link.id} if summary else link.model_dump(mode="json"),
                    )
                )
                edges.append(
                    TrackerGraphEdgeOut(
                        id=f"link:{link.id}:{link_target}",
                        type="link",
                        source=source,
                        target=link_target,
                        label=link.link_kind.value,
                    )
                )
        if summary:
            # The UI deliberately omits ticket metadata. Recover only possible
            # scope decisions for diagnostics without widening public snapshots.
            ids = {
                t.id
                for t in tickets
                if t.parent_ticket_id is not None
                and t.status
                in {
                    TrackerItemStatus.DEFERRED,
                    TrackerItemStatus.SKIPPED,
                    TrackerItemStatus.ABORTED,
                }
            }
            if ids:
                scopes = dict(
                    self._s.exec(
                        select(
                            TrackerTicket.id, col(TrackerTicket.metadata_json)["delivery_scope"]
                        ).where(col(TrackerTicket.id).in_(ids))
                    ).all()
                )
                tickets = [
                    t.model_copy(
                        update={
                            "metadata_json": {
                                **(t.metadata_json or {}),
                                "delivery_scope": scopes[t.id],
                            }
                        }
                    )
                    if scopes.get(t.id) is not None
                    else t
                    for t in tickets
                ]
        return TrackerGraphOut(
            nodes=nodes,
            edges=edges,
            warnings=self._graph_advisory_warnings(tasks, tickets, dependencies),
            layout_hints={
                "direction": "LR",
                "group_by": "task",
                "edge_semantics": {
                    "contains": "Attached under task or workflow step; does not affect readiness.",
                    "dependency": (
                        "The edge label distinguishes blocking prerequisites from workflow "
                        "step activation."
                    ),
                    "link": "External reference only.",
                },
            },
        )

    def _graph_advisory_warnings(
        self,
        tasks: list[TrackerTaskOut],
        tickets: list[TrackerTicketOut],
        dependencies: list[TrackerDependencyOut],
    ) -> list[str]:
        warnings: list[str] = []
        tickets_by_task: dict[str, list[TrackerTicketOut]] = {}
        tickets_by_key = {ticket.key: ticket for ticket in tickets}
        for ticket in tickets:
            if not is_excluded_child(ticket, tickets_by_key.get(ticket.parent_ticket_key or "")):
                tickets_by_task.setdefault(ticket.task_key, []).append(ticket)
        dependency_keys_by_task: dict[str, set[tuple[str, str]]] = {}
        for task_key, task_tickets in tickets_by_task.items():
            task_ticket_keys = {ticket.key for ticket in task_tickets}
            dependency_keys_by_task[task_key] = {
                (dependency.ticket_key, dependency.depends_on_ticket_key)
                for dependency in dependencies
                if dependency.ticket_key in task_ticket_keys
                and dependency.depends_on_ticket_key in task_ticket_keys
            }

        task_title_by_key = {task.key: task.title for task in tasks}
        task_by_key = {task.key: task for task in tasks}
        for task_key, task_tickets in tickets_by_task.items():
            task = task_by_key.get(task_key)
            if (
                task is not None
                and task.status == TrackerItemStatus.IN_PROGRESS
                and task_tickets
                and all(_is_terminal_tracker_status(ticket.status) for ticket in task_tickets)
            ):
                warnings.append(
                    f"Task {task_key} is in-progress but all child tickets are terminal; "
                    "reconcile the parent lifecycle."
                )
            for ticket in task_tickets:
                resume_condition = (
                    ticket.metadata_json.get("resume_condition")
                    if isinstance(ticket.metadata_json, dict)
                    else None
                )
                if (
                    ticket.status == TrackerItemStatus.DEFERRED
                    and not ticket.blocker_reason
                    and not (isinstance(resume_condition, str) and resume_condition.strip())
                ):
                    warnings.append(
                        f"Ticket {ticket.key} is deferred without a named resume condition."
                    )
            if task is not None and task.source_kind == TrackerSourceKind.WORKFLOW:
                edges = dependency_keys_by_task.get(task_key, set())
                dependent_ticket_keys = {ticket_key for ticket_key, _ in edges}
                roots = [
                    ticket for ticket in task_tickets if ticket.key not in dependent_ticket_keys
                ]
                workflow_roots = [
                    ticket for ticket in roots if self._graph_is_workflow_step_mirror_ticket(ticket)
                ]
                if len(roots) != 1 or len(workflow_roots) != 1:
                    sample = ", ".join(ticket.key for ticket in roots[:3])
                    suffix = "..." if len(roots) > 3 else ""
                    warnings.append(
                        "Workflow-backed task "
                        f"{task_key} should have exactly one root workflow step ticket; "
                        f"found root tickets ({sample}{suffix}). Child tickets must attach "
                        "to a run-plan step and dependency-bridge into the workflow spine."
                    )
            active_tickets = [
                ticket for ticket in task_tickets if not _is_terminal_tracker_status(ticket.status)
            ]
            if len(active_tickets) < 5:
                continue
            edges = dependency_keys_by_task.get(task_key, set())
            minimum_edges = max(2, len(active_tickets) // 2)
            if len(edges) < minimum_edges:
                warnings.append(
                    "Task "
                    f"{task_key} has {len(active_tickets)} nonterminal tickets but only "
                    f"{len(edges)} dependency relations; review whether the plan is missing "
                    "blocking edges."
                )
            linked_ticket_keys = {ticket_key for edge in edges for ticket_key in edge}
            isolated = [
                ticket.key for ticket in active_tickets if ticket.key not in linked_ticket_keys
            ]
            if len(isolated) >= 3 and len(isolated) >= (len(active_tickets) + 1) // 2:
                sample = ", ".join(isolated[:3])
                suffix = "..." if len(isolated) > 3 else ""
                warnings.append(
                    "Task "
                    f"{task_key} has {len(isolated)} nonterminal tickets without dependency "
                    f"links ({sample}{suffix}); review isolated work before implementation."
                )

        dependencies_by_ticket = {
            ticket_key: [
                dependency for dependency in dependencies if dependency.ticket_key == ticket_key
            ]
            for ticket_key in {ticket.key for ticket in tickets}
        }
        declared_lanes = self._workflow_gate_lane_keys(tickets)
        for ticket in tickets:
            if _is_terminal_tracker_status(ticket.status):
                continue
            text = " ".join(
                [
                    ticket.key,
                    ticket.title,
                    ticket.goal or "",
                    task_title_by_key.get(ticket.task_key, ""),
                ]
            ).lower()
            looks_like_pre_gate = ("gate" in text or "review" in text) and (
                "before" in text or "pre-" in text or "pre " in text
            )
            dependency_count = len(dependencies_by_ticket.get(ticket.key, []))
            if (
                is_workflow_gate_child(lane_key=declared_lanes.get(ticket.id, ticket.lane_key))
                and looks_like_pre_gate
                and dependency_count >= 2
                and (ticket.run_plan_id is None or ticket.status != TrackerItemStatus.NOT_STARTED)
            ):
                warnings.append(
                    "Review/gate ticket "
                    f"{ticket.key} depends on {dependency_count} tickets; confirm dependency "
                    "direction if this gate should unblock implementation work."
                )
        warnings.extend(
            self._workflow_graph_advisory_warnings(
                tickets=tickets, dependencies=dependencies, declared_lanes=declared_lanes
            )
        )
        return warnings

    def _workflow_graph_advisory_warnings(
        self,
        *,
        tickets: list[TrackerTicketOut],
        dependencies: list[TrackerDependencyOut],
        declared_lanes: dict[int, str],
    ) -> list[str]:
        warnings: list[str] = []
        tickets_by_key = {ticket.key: ticket for ticket in tickets}
        dependency_edges = {
            (dependency.depends_on_ticket_key, dependency.ticket_key) for dependency in dependencies
        }
        activation_edges = {
            (dependency.depends_on_ticket_key, dependency.ticket_key)
            for dependency in dependencies
            if dependency.dependency_type == ACTIVATES_DEPENDENCY_TYPE
        }
        children_by_parent: dict[str, list[TrackerTicketOut]] = {}
        for ticket in tickets:
            if ticket.parent_ticket_key and not is_excluded_child(
                ticket, tickets_by_key.get(ticket.parent_ticket_key)
            ):
                children_by_parent.setdefault(ticket.parent_ticket_key, []).append(ticket)
        paths_by_parent: dict[str, set[tuple[str, str]]] = {}
        for parent_key, children in children_by_parent.items():
            parent = tickets_by_key.get(parent_key)
            if parent is None or parent.run_plan_id is None:
                continue
            owners = {}
            if any(child.kind == TrackerTicketKind.GROUP for child in children):
                owners = {
                    row.key: row.parent_ticket_key
                    for row in tickets
                    if row.task_key == parent.task_key
                    and row.run_plan_id == parent.run_plan_id
                    and row.run_plan_step_id == parent.run_plan_step_id
                    and row.parent_ticket_key
                }
            child_keys = {
                child.key
                for child in children
                if child.task_id == parent.task_id
                and child.run_plan_id == parent.run_plan_id
                and child.run_plan_step_id == parent.run_plan_step_id
            }
            directly_bridged = {key for key in child_keys if (parent.key, key) in activation_edges}
            paths = workflow_scope_paths(
                parent_key, child_keys, owners, dependency_edges, directly_bridged
            )
            paths_by_parent[parent_key] = paths
            open_children = [
                child.key for child in children if not _is_terminal_tracker_status(child.status)
            ]
            if open_children and _is_terminal_tracker_status(parent.status):
                sample = ", ".join(open_children[:3])
                suffix = "..." if len(open_children) > 3 else ""
                state = (
                    "is complete while"
                    if parent.status.value == TrackerItemStatus.COMPLETE.value
                    else f"is {parent.status.value} while"
                )
                warnings.append(
                    "Workflow step "
                    f"{parent.key} {state} attached child tickets remain open "
                    f"({sample}{suffix})."
                )
            if _is_closed_tracker_scope(parent.status, [child.status for child in children]):
                continue
            if not directly_bridged:
                warnings.append(
                    "Workflow step "
                    f"{parent.key} has attached child tickets but no activation bridge from "
                    "the step ticket. Attachment is containment only; add an activates edge "
                    "before execution."
                )
            for child in children:
                if not dependency_path_exists(parent.key, child.key, paths):
                    warnings.append(
                        "Workflow child "
                        f"{child.key} is attached to {parent.key} but is not reachable from "
                        "that step through dependency edges."
                    )
                if declared_lanes.get(child.id) == "done":
                    warnings.append(
                        f"Workflow child {child.key} has no retained lane declaration; "
                        "review its role. Gate containment is unknown for this child."
                    )
            gate_child_keys = {
                child.key
                for child in children
                if is_workflow_gate_child(
                    lane_key=declared_lanes.get(child.id, child.lane_key),
                )
            }
            bypassing_gate_children = bypassing_workflow_gate_children(
                [child.key for child in children],
                gate_child_keys,
                paths,
                unknown_child_nodes={
                    child.key for child in children if declared_lanes.get(child.id) == "done"
                },
            )
            if bypassing_gate_children:
                sample = ", ".join(bypassing_gate_children[:3])
                suffix = "..." if len(bypassing_gate_children) > 3 else ""
                warnings.append(
                    "Workflow step "
                    f"{parent.key} has verification/docs/signoff/release child tickets that "
                    f"can bypass delivery work ({sample}{suffix}). Make them depend on "
                    "terminal delivery child tickets."
                )
        step_tickets = [
            ticket
            for ticket in tickets
            if ticket.run_plan_id is not None
            and ticket.run_plan_step_id is not None
            and ticket.parent_ticket_key is None
        ]
        for step_ticket in step_tickets:
            if _is_terminal_tracker_status(step_ticket.status):
                continue
            prior_steps = [
                tickets_by_key[dependency_key]
                for dependency_key, ticket_key in dependency_edges
                if ticket_key == step_ticket.key
                and dependency_key in tickets_by_key
                and tickets_by_key[dependency_key].run_plan_id == step_ticket.run_plan_id
                and tickets_by_key[dependency_key].run_plan_step_id is not None
                and tickets_by_key[dependency_key].parent_ticket_key is None
            ]
            direct_dependencies = {
                dependency_key
                for dependency_key, ticket_key in dependency_edges
                if ticket_key == step_ticket.key
            }
            for prior_step in prior_steps:
                prior_children = children_by_parent.get(prior_step.key, [])
                terminal_child_keys = terminal_workflow_children(
                    [child.key for child in prior_children],
                    paths_by_parent.get(prior_step.key, set()),
                )
                missing = [
                    child_key
                    for child_key in terminal_child_keys
                    if child_key not in direct_dependencies
                ]
                if missing:
                    sample = ", ".join(missing[:3])
                    suffix = "..." if len(missing) > 3 else ""
                    warnings.append(
                        "Workflow step "
                        f"{step_ticket.key} depends on prior step {prior_step.key} but not "
                        f"its terminal child tickets ({sample}{suffix}). Add terminal-child "
                        "handoff dependencies so the next step cannot start early."
                    )
        return warnings

    def _graph_is_workflow_step_mirror_ticket(self, ticket: TrackerTicketOut) -> bool:
        return (
            ticket.source_kind == TrackerSourceKind.WORKFLOW
            and ticket.parent_ticket_key is None
            and ticket.run_plan_id is not None
            and ticket.run_plan_step_id is not None
        )


__all__ = [
    "TrackerGraphMixin",
]
