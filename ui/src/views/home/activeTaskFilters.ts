import type { SchemaActiveTaskOut } from '@/api'
import { executionRole, executionStatus } from '@/lib/task-tracker/execution'
import { taskDeliveryState } from '@/lib/task-tracker/delivery'

export const taskScopes = [
  { value: 'active', label: 'In progress' }, { value: 'stopped', label: 'Stopped' },
  { value: 'waiting', label: 'Waiting' }, { value: 'all', label: 'All' },
]
export type TaskFilters = { status: string; project: string; agent: string; priority: string }
export function emptyFilters(status = 'all'): TaskFilters {
  return { status, project: '', agent: '', priority: '' }
}

export function taskScope(row: SchemaActiveTaskOut) {
  if (row.active_execution) return 'active'
  const status = taskDeliveryState(row)?.status
  return status === 'stopped' ? 'stopped' : status === 'queued' ? 'waiting' : 'active'
}

export function taskAgent(row: SchemaActiveTaskOut) {
  const execution = row.active_execution ?? (row.delivery && row.agent_stats?.last_execution)
  return execution ? execution.host_key : row.owner || 'Unassigned'
}

export function matchesTask(row: SchemaActiveTaskOut, filters: TaskFilters, query: string) {
  if (filters.status !== 'all' && filters.status !== taskScope(row)) return false
  if (filters.project && filters.project !== String(row.project_id)) return false
  if (filters.priority && filters.priority !== row.priority_key) return false
  if (filters.agent && filters.agent !== taskAgent(row)) return false
  const search = query.trim().toLocaleLowerCase()
  if (!search) return true
  const execution = row.active_execution ?? (row.delivery && row.agent_stats?.last_execution)
  return [row.project.name, '#' + row.id, row.key, row.title, row.priority_key,
    row.owner, execution?.host_key, execution?.agent, execution?.model,
    execution && executionRole(execution.agent), executionStatus(row.status, row.active_execution, taskDeliveryState(row)).label,
    taskScopes.find(option => option.value === taskScope(row))?.label,
  ].some(value => value?.toLocaleLowerCase().includes(search))
}
