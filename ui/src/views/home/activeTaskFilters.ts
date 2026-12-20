import type { SchemaActiveTaskOut } from '@/api'
import { trackerStatus } from '@/design/status'
import { executionRole, executionStatus } from '@/lib/task-tracker/execution'
import { stopContextReason, taskDeliveryState, type TaskDeliveryStopContext } from '@/lib/task-tracker/delivery'

export const taskScopes = [
  { value: 'active', label: 'In progress' }, { value: 'stopped', label: 'Stopped' },
  { value: 'failed', label: 'Failed' }, { value: 'waiting', label: 'Waiting' },
  { value: 'all', label: 'All' },
]
export type TaskFilters = { status: string; project: string; agent: string; priority: string }
export function emptyFilters(status = 'all'): TaskFilters {
  return { status, project: '', agent: '', priority: '' }
}

// A failed attempt can stop delivery while the parent task stays in progress.
// Prior ticket counts and reason text do not describe the current attempt.
const failureCodes = new Set<TaskDeliveryStopContext['code']>([
  'agent_failed', 'native_failure', 'output_validation', 'candidate_validation', 'repair_limit',
])

export function homeTaskState(row: SchemaActiveTaskOut) {
  const delivery = taskDeliveryState(row)
  const badge = executionStatus(row.status, row.active_execution, delivery)
  if (row.active_execution) return { scope: 'active', badge, reason: null }
  const stop = delivery?.stop_context
  const reason = delivery?.reason ?? (stop ? stopContextReason(stop) : null)
  if (row.status === 'failed' || (stop && failureCodes.has(stop.code))) {
    return { scope: 'failed', badge: trackerStatus.failed, reason }
  }
  if (delivery?.status === 'stopped') {
    return { scope: 'stopped', badge: stop?.code === 'agent_blocked' ? { ...badge, label: 'Blocked' } : badge, reason }
  }
  return { scope: delivery?.status === 'queued' || delivery?.status === 'paused' ? 'waiting' : 'active', badge, reason }
}

export function taskAgent(row: SchemaActiveTaskOut) {
  const execution = row.active_execution ?? (row.delivery && row.agent_stats?.last_execution)
  return execution ? execution.host_key : row.owner || 'Unassigned'
}

export function matchesTask(row: SchemaActiveTaskOut, filters: TaskFilters, query: string) {
  if (filters.project && filters.project !== String(row.project_id)) return false
  if (filters.priority && filters.priority !== row.priority_key) return false
  if (filters.agent && filters.agent !== taskAgent(row)) return false
  const search = query.trim().toLocaleLowerCase()
  if (filters.status === 'all' && !search) return true
  const { scope, badge } = homeTaskState(row)
  if (filters.status !== 'all' && filters.status !== scope) return false
  if (!search) return true
  const execution = row.active_execution ?? (row.delivery && row.agent_stats?.last_execution)
  return [row.project.name, '#' + row.id, row.key, row.title, row.priority_key,
    row.owner, execution?.host_key, execution?.agent, execution?.model,
    execution && executionRole(execution.agent), badge.label,
    taskScopes.find(option => option.value === scope)?.label,
  ].some(value => value?.toLocaleLowerCase().includes(search))
}
