import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import { deliveryControlStatus, taskDeliveryState } from '@/lib/task-tracker/delivery'
import { parseStackOsDate } from '@/lib/stackos/time'
import type { SchemaTaskResultItem } from '@/api'
import { toLibrarySource, type LibraryPayloads, type LibrarySource } from '@/lib/librarySources'
import type {
  TrackerSnapshot,
  TrackerStatus,
  TrackerTask,
  TrackerTicket,
} from '@/lib/task-tracker/types'

import type { GraphBlockFilter, StatusFilter, TaskProgressRow } from './viewTypes'
import type { BoardFilterClause, BoardFilterState } from './boardFilters'

export interface TrackerControlFilters {
  search: string
  status: StatusFilter
  workflow: string
  assignee: string
  ticketStatus?: StatusFilter
  blocked?: boolean
}

export interface TrackerGraphFilters {
  statuses: TrackerStatus[]
  blocks: GraphBlockFilter[]
}

export function taskResultSource(item: SchemaTaskResultItem): LibrarySource {
  return toLibrarySource(item.source_kind, item.data as LibraryPayloads[typeof item.source_kind])
}

export function groupTicketsByTask(tickets: TrackerTicket[]): Map<string, TrackerTicket[]> {
  const groups = new Map<string, TrackerTicket[]>()
  for (const ticket of tickets) {
    const group = groups.get(ticket.task_key) ?? []
    group.push(ticket)
    groups.set(ticket.task_key, group)
  }
  for (const group of groups.values()) {
    group.sort((a, b) => a.order_index - b.order_index || a.id - b.id)
  }
  return groups
}

export function buildWorkflowOptions(
  tasks: TrackerTask[],
): Array<{ value: string; label: string }> {
  const values = new Set<string>()
  for (const task of tasks) {
    const source = task.source_json ?? {}
    for (const key of ['template_key', 'run_plan_key']) {
      const value = source[key]
      if (typeof value === 'string' && value) values.add(value)
    }
  }
  return [
    { value: '', label: 'All workflows' },
    ...Array.from(values)
      .sort()
      .map((value) => ({ value, label: value })),
  ]
}

export function buildAssigneeOptions(
  tasks: TrackerTask[],
  tickets: TrackerTicket[],
): Array<{ value: string; label: string }> {
  const values = new Set([
    ...tasks.flatMap((task) => task.owner ? [task.owner] : []),
    ...tickets.flatMap((ticket) => (ticket.assignee ? [ticket.assignee] : [])),
    ...tasks.flatMap((task) => task.ticket_summary?.assignees ?? []),
  ])
  return [
    { value: '', label: 'All assignees' },
    ...Array.from(values)
      .sort()
      .map((value) => ({ value, label: value })),
  ]
}

export function buildTaskProgressRows(
  tasks: TrackerTask[],
  ticketsByTask: Map<string, TrackerTicket[]>,
  filters: TrackerControlFilters,
): TaskProgressRow[] {
  const ticketTitles = new Map([...ticketsByTask.values()].flat().map(ticket => [ticket.key, ticket.title]))
  return tasks
    .map((task) => {
      const taskTickets = ticketsByTask.get(task.key) ?? []
      const summary = taskTickets.length > 0 ? null : task.ticket_summary
      const completedCount = summaryCount(summary, taskTickets, 'complete')
      const deferredCount = summaryCount(summary, taskTickets, 'deferred')
      const abortedCount = summaryCount(summary, taskTickets, 'aborted')
      const failedCount = summaryCount(summary, taskTickets, 'failed')
      const skippedCount = summaryCount(summary, taskTickets, 'skipped')
      const terminalCount =
        summary?.terminal_count ??
        completedCount + deferredCount + abortedCount + failedCount + skippedCount
      const inProgressCount = summaryCount(summary, taskTickets, 'in-progress')
      const blockedCount = summary?.blocked_count ?? taskTickets.filter(isGraphBlockedTicket).length
      const totalCount = summary?.total_count ?? taskTickets.length
      const openTickets = taskTickets.filter(isOpenTicket)
      const blockedByTitles = summary?.blocked_by_titles ?? (
        !isTerminalTrackerStatus(task.status) && openTickets.length && openTickets.every(ticket => ticket.blocked_by.length)
          ? [...new Set(openTickets.flatMap(ticket => ticket.blocked_by_titles ?? ticket.blocked_by.map(key => ticketTitles.get(key) ?? key)))] : []
      )
      return {
        id: task.id,
        key: task.key,
        task,
        tickets: taskTickets,
        completedCount,
        deferredCount,
        abortedCount,
        failedCount,
        skippedCount,
        terminalCount,
        totalCount,
        inProgressCount,
        blockedCount,
        blockedByTitles,
        percent: totalCount > 0 ? Math.round((terminalCount / totalCount) * 100) : 0,
        workflowLabel: taskWorkflowLabel(task),
        currentDetail: taskCurrentDetail(task, totalCount, {
          completedCount,
          deferredCount,
          abortedCount,
          failedCount,
          skippedCount,
          inProgressCount,
          blockedCount,
        }),
      }
    })
    .filter((row) => taskRowMatchesControls(row, filters))
    .sort(newestTaskFirst)
}

export function taskRowMatchesControls(
  row: TaskProgressRow,
  filters: TrackerControlFilters,
): boolean {
  const { task, tickets } = row
  const summary = tickets.length > 0 ? null : task.ticket_summary
  const query = normalizedSearch(filters.search)
  if (filters.status !== 'all' && task.status !== filters.status) return false
  if (filters.blocked && row.blockedCount === 0) return false
  if (
    filters.ticketStatus && filters.ticketStatus !== 'all' &&
    !tickets.some((ticket) => ticket.status === filters.ticketStatus) &&
    !summary?.status_counts[filters.ticketStatus]
  ) {
    return false
  }
  if (
    filters.assignee &&
    task.owner !== filters.assignee &&
    !tickets.some((ticket) => ticket.assignee === filters.assignee) &&
    !summary?.assignees.includes(filters.assignee)
  ) {
    return false
  }
  if (!taskMatchesWorkflow(task, filters.workflow)) return false
  if (!query) return true
  return includesSearch(
    [
      task.key,
      task.title,
      task.goal,
      task.description,
      task.owner ?? '',
      row.workflowLabel,
      summary?.search_text ?? '',
      ...tickets.flatMap((ticket) => [
        ticket.key,
        ticket.title,
        ticket.goal,
        ticket.outcome ?? '',
        ticket.assignee ?? '',
      ]),
    ],
    query,
  )
}

/** Board-only projection: Graph keeps the unfiltered newest-first source rows. */
export function projectBoardRows(
  rows: TaskProgressRow[],
  state: BoardFilterState,
  now: Date = new Date(),
): TaskProgressRow[] {
  const days = { 'past-day': 1, 'past-week': 7, 'past-month': 30 }
  return rows.filter(row => {
    if (!state.clauses.every(clause => matchesBoardClause(row, clause))) return false
    if (row.task.status !== 'complete' || state.completed === 'all') return true
    if (state.completed === 'none' || !row.task.completed_at) return false
    const elapsed = now.getTime() - parseStackOsDate(row.task.completed_at).getTime()
    return elapsed >= 0 && elapsed <= days[state.completed] * 86_400_000
  }).sort((a, b) => a.task.order_index - b.task.order_index || newestTaskFirst(a, b))
}

function matchesBoardClause(row: TaskProgressRow, clause: BoardFilterClause): boolean {
  const base: TrackerControlFilters = { search: '', status: 'all', workflow: '', assignee: '' }
  let matches: boolean
  switch (clause.field) {
    case 'text': return taskRowMatchesControls(row, { ...base, search: clause.value })
    case 'blocked': return taskRowMatchesControls(row, { ...base, blocked: true })
    case 'ticket-status': return taskRowMatchesControls(row, { ...base, ticketStatus: clause.value })
    case 'status': matches = clause.values.some(value => value === row.task.board_column); break
    case 'priority': matches = clause.values.some(value => value === row.task.priority_key); break
    case 'workflow': matches = taskMatchesWorkflow(row.task, clause.value); break
    case 'assignee': matches = taskRowMatchesControls(row, { ...base, assignee: clause.value }); break
  }
  return clause.operator === 'is-not' ? !matches : matches
}

function newestTaskFirst(a: TaskProgressRow, b: TaskProgressRow): number {
  return parseStackOsDate(b.task.created_at).getTime() - parseStackOsDate(a.task.created_at).getTime() || b.id - a.id
}

export function selectGraphVisibleTickets(
  tickets: TrackerTicket[],
  filters: TrackerGraphFilters,
): TrackerTicket[] {
  if (!filters.statuses.length && !filters.blocks.length) return tickets
  const matchedTickets = tickets.filter((ticket) => graphTicketMatchesFilters(ticket, filters))
  const visibleKeys = new Set(matchedTickets.map((ticket) => ticket.key))
  if (filters.blocks.includes('blocked')) {
    for (const ticket of matchedTickets) {
      for (const blockerKey of ticket.blocked_by) visibleKeys.add(blockerKey)
    }
  }
  return tickets.filter((ticket) => visibleKeys.has(ticket.key))
}

export function graphTicketMatchesFilters(
  ticket: TrackerTicket,
  filters: TrackerGraphFilters,
): boolean {
  const statusMatches = !filters.statuses.length || filters.statuses.includes(ticket.status)
  const blockKind: GraphBlockFilter = isGraphBlockedTicket(ticket) ? 'blocked' : 'open'
  const blockMatches = !filters.blocks.length || filters.blocks.includes(blockKind)
  return statusMatches && blockMatches
}

export function buildFilteredTrackerSnapshot(
  snapshot: TrackerSnapshot | null,
  activeTask: TrackerTask | null,
  activeTickets: TrackerTicket[],
  focusedGraph: TrackerSnapshot | null,
): TrackerSnapshot | null {
  if (!snapshot || !activeTask) return null
  const visibleTicketIds = new Set(activeTickets.map((ticket) => ticket.id))
  const graphNodeIds = new Set(activeTickets.map((ticket) => `ticket:${ticket.key}`))
  const graph = focusedGraph?.graph
    ? {
        ...focusedGraph.graph,
        nodes: focusedGraph.graph.nodes.filter((node) => graphNodeIds.has(node.id)),
        edges: focusedGraph.graph.edges.filter(
          (edge) =>
            edge.type === 'dependency' &&
            graphNodeIds.has(edge.source) &&
            graphNodeIds.has(edge.target),
        ),
      }
    : null
  const dependencies = focusedGraph?.dependencies ?? snapshot.dependencies
  const links = focusedGraph?.links ?? snapshot.links
  const visibleTicketKeys = new Set(activeTickets.map((ticket) => ticket.key))
  return {
    ...snapshot,
    tasks: [activeTask],
    tickets: activeTickets,
    dependencies: dependencies.filter(
      (dependency) =>
        visibleTicketKeys.has(dependency.ticket_key) &&
        visibleTicketKeys.has(dependency.depends_on_ticket_key),
    ),
    links: links.filter(
      (link) =>
        (link.ticket_id !== null && visibleTicketIds.has(link.ticket_id)) ||
        (link.task_id !== null && link.task_id === activeTask.id),
    ),
    graph,
  }
}

export function mergeFocusedTrackerSnapshot(
  base: TrackerSnapshot,
  focused: TrackerSnapshot,
): TrackerSnapshot {
  const focusedTask = focused.tasks[0]
  if (!focusedTask) return base
  const existingTask = base.tasks.find((task) => task.key === focusedTask.key)
  const mergedTask = {
    ...focusedTask,
    ticket_summary: focusedTask.ticket_summary ?? existingTask?.ticket_summary,
  }
  return {
    ...base,
    tasks: [...base.tasks.filter((task) => task.key !== focusedTask.key), mergedTask],
    tickets: [
      ...base.tickets.filter((ticket) => ticket.task_key !== focusedTask.key),
      ...focused.tickets,
    ],
  }
}

export function isOpenTicket(ticket: TrackerTicket): boolean {
  return !isTerminalTrackerStatus(ticket.status)
}

export function isGraphBlockedTicket(ticket: TrackerTicket): boolean {
  return isOpenTicket(ticket) && (ticket.blocked_by.length > 0 || Boolean(ticket.blocker_reason))
}

/** Navigation only. Follow the task's recorded activity, respecting the visible ticket set. */
export function currentTaskTicket(task: TrackerTask | null | undefined, tickets: TrackerTicket[]) {
  const delivery = taskDeliveryState(task)
  if (task && delivery?.ticketKey && deliveryControlStatus(task.status, delivery)) {
    const interrupted = tickets.find(row => row.key === delivery.ticketKey && row.status === 'in-progress')
    if (interrupted) return interrupted
  }
  const active = delivery?.status === 'stopped' ? delivery.ticketKey : task?.active_execution?.ticket_key
  return tickets.find(row => row.key === active)
    ?? tickets.find(row => row.status === 'in-progress')
    ?? tickets.find(row => row.status === 'not-started' && !isGraphBlockedTicket(row))
    ?? tickets.find(isOpenTicket)
    ?? tickets.at(-1)
}

export function countStatuses(statuses: TrackerStatus[]): Record<TrackerStatus, number> {
  return statuses.reduce((counts, status) => {
    counts[status] += 1
    return counts
  }, emptyStatusCounts())
}

function taskWorkflowLabel(task: TrackerTask): string {
  const source = task.source_json ?? {}
  if (typeof source.run_plan_key === 'string' && source.run_plan_key) return source.run_plan_key
  if (typeof source.template_key === 'string' && source.template_key) return source.template_key
  if (typeof source.run_plan_id === 'number') return `run #${source.run_plan_id}`
  return task.source_kind
}

function taskCurrentDetail(
  task: TrackerTask,
  totalCount: number,
  counts: {
    completedCount: number
    deferredCount: number
    abortedCount: number
    failedCount: number
    skippedCount: number
    inProgressCount: number
    blockedCount: number
  },
): string {
  if (counts.blockedCount > 0) return `${counts.blockedCount} blocked`
  if (counts.inProgressCount > 0) return `${counts.inProgressCount} in progress`
  if (counts.failedCount > 0)
    return `${counts.completedCount} complete, ${counts.failedCount} failed`
  if (counts.abortedCount > 0)
    return `${counts.completedCount} complete, ${counts.abortedCount} aborted`
  if (counts.deferredCount > 0) {
    return `${counts.completedCount} complete, ${counts.deferredCount} deferred`
  }
  if (counts.skippedCount > 0)
    return `${counts.completedCount} complete, ${counts.skippedCount} skipped`
  if (task.status === 'complete') return 'complete'
  if (!totalCount) return task.status
  return `${totalCount} tickets`
}

function taskMatchesWorkflow(task: TrackerTask, workflow: string): boolean {
  if (!workflow) return true
  const source = task.source_json ?? {}
  return source.template_key === workflow || source.run_plan_key === workflow
}

function countTicketStatus(tickets: TrackerTicket[], status: TrackerStatus): number {
  return tickets.filter((ticket) => ticket.status === status).length
}

function summaryCount(
  summary: TrackerTask['ticket_summary'],
  tickets: TrackerTicket[],
  status: TrackerStatus,
): number {
  return summary?.status_counts[status] ?? countTicketStatus(tickets, status)
}

function normalizedSearch(search: string): string {
  return search.trim().toLowerCase()
}

function includesSearch(values: string[], search: string): boolean {
  return values.join(' ').toLowerCase().includes(search)
}

function emptyStatusCounts(): Record<TrackerStatus, number> {
  return {
    'not-started': 0,
    'in-progress': 0,
    complete: 0,
    deferred: 0,
    aborted: 0,
    failed: 0,
    skipped: 0,
  }
}
