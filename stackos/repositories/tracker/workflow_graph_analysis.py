"""Pure workflow-backed tracker graph facts."""

from __future__ import annotations

from collections.abc import Hashable, Iterable

from stackos.db.models import TrackerTicket
from stackos.repositories.tracker.schema import (
    TrackerDeliveryScopeExclusion,
    TrackerTicketOut,
    TrackerTicketSummaryOut,
)

type Ticket = TrackerTicket | TrackerTicketOut | TrackerTicketSummaryOut

_WORKFLOW_GATE_LANES = {"verification", "review", "release", "docs", "qa"}


def is_excluded_child(ticket: Ticket, parent: Ticket | None) -> bool:
    """A validated scope decision settles containment, never an explicit dependency."""
    if (
        parent is None
        or parent.id == ticket.id
        or parent.id != ticket.parent_ticket_id
        or parent.task_id != ticket.task_id
        or parent.project_id != ticket.project_id
        or not isinstance(ticket.metadata_json, dict)
    ):
        return False
    try:
        return (
            TrackerDeliveryScopeExclusion.from_metadata(
                ticket.metadata_json, status=ticket.status, parent_ticket_key=parent.key
            )
            is not None
        )
    except ValueError:
        return False


def is_workflow_gate_child(
    *,
    lane_key: str,
) -> bool:
    """Identify a declared gate lane resolved by the caller from tracker provenance.

    Attachment supplies provenance; dependency paths establish containment.
    Unrecognized lanes have no declared gate role. Free-form ticket prose and
    assignee names cannot supply that missing declaration.
    """

    return lane_key in _WORKFLOW_GATE_LANES


def dependency_path_exists[Node: Hashable](
    source: Node,
    target: Node,
    dependency_edges: set[tuple[Node, Node]],
) -> bool:
    """Return whether ``target`` is downstream of ``source``."""

    queue = [source]
    seen: set[Node] = set()
    while queue:
        current = queue.pop(0)
        if current == target:
            return True
        if current in seen:
            continue
        seen.add(current)
        for dependency_node, dependent_node in dependency_edges:
            if dependency_node == current and dependent_node not in seen:
                queue.append(dependent_node)
    return False


def workflow_scope_paths[Node: Hashable](
    parent: Node,
    children: set[Node],
    parent_by_node: dict[Node, Node],
    dependency_edges: set[tuple[Node, Node]],
    activation_targets: set[Node],
) -> set[tuple[Node, Node]]:
    """Retain sibling paths through descendants, never through another branch.

    Containment only bounds the search. Every hop must be a dependency, and
    a path through a nested group never substitutes for a direct activation.
    """
    direct = children | {parent}
    dependency_edges = {
        (source, target)
        for source, target in dependency_edges
        if source != parent or target in activation_targets
    }
    if not parent_by_node:
        return {edge for edge in dependency_edges if edge[0] in direct and edge[1] in direct}
    descendants: dict[Node, set[Node]] = {}
    for child, owner in parent_by_node.items():
        descendants.setdefault(owner, set()).add(child)
    scope = set(direct)
    pending = list(children)
    while pending:
        added = descendants.get(pending.pop(), set()) - scope
        scope.update(added)
        pending.extend(added)

    downstream: dict[Node, set[Node]] = {}
    for source, target in dependency_edges:
        if source in scope and target in scope:
            downstream.setdefault(source, set()).add(target)
    paths: set[tuple[Node, Node]] = set()
    for source in direct:
        pending = list(downstream.get(source, ()))
        seen: set[Node] = set()
        while pending:
            target = pending.pop()
            if target in direct:
                paths.add((source, target))
            elif target not in seen:
                seen.add(target)
                pending.extend(downstream.get(target, ()))
    return paths


def terminal_workflow_children[Node: Hashable](
    child_nodes: Iterable[Node],
    dependency_edges: set[tuple[Node, Node]],
) -> list[Node]:
    """Return child nodes with no dependent sibling, preserving child order."""

    ordered_children = list(child_nodes)
    child_set = set(ordered_children)
    depended_on_by_sibling = {
        dependency_node
        for dependency_node, dependent_node in dependency_edges
        if dependency_node in child_set and dependent_node in child_set
    }
    return [child for child in ordered_children if child not in depended_on_by_sibling]


def bypassing_workflow_gate_children[Node: Hashable](
    child_nodes: Iterable[Node],
    gate_child_nodes: set[Node],
    dependency_edges: set[tuple[Node, Node]],
    *,
    unknown_child_nodes: set[Node] | None = None,
) -> list[Node]:
    """Return gate children that are not downstream of every delivery child."""

    ordered_children = list(child_nodes)
    gate_children = [child for child in ordered_children if child in gate_child_nodes]
    unknown_children = unknown_child_nodes or set()
    delivery_children = [
        child
        for child in ordered_children
        if child not in gate_child_nodes and child not in unknown_children
    ]
    if not gate_children or not delivery_children:
        return []
    child_set = set(ordered_children)
    scoped_edges = {
        edge for edge in dependency_edges if edge[0] in child_set and edge[1] in child_set
    }
    return [
        gate_child
        for gate_child in gate_children
        if not all(
            dependency_path_exists(delivery_child, gate_child, scoped_edges)
            for delivery_child in delivery_children
        )
    ]


__all__ = [
    "bypassing_workflow_gate_children",
    "dependency_path_exists",
    "is_excluded_child",
    "is_workflow_gate_child",
    "terminal_workflow_children",
    "workflow_scope_paths",
]
