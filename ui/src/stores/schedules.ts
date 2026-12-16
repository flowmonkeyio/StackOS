// Project schedule setup and actual execution projection. Usage stays backend-owned.

import { ref } from 'vue'
import { defineStore } from 'pinia'

import { ApiError, apiFetch, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { usageAfter, usageCheckpoint, type UsageProjection } from '@/lib/usageUpdates'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'
import type { components } from '@/api'

export type ScheduledJob = components['schemas']['ScheduledJobOut']
export type ScheduledRun = components['schemas']['ScheduledRunOut']
export type ScheduleConfiguration = components['schemas']['ScheduleUpsertRequest']

export const useSchedulesStore = defineStore('schedules', () => {
  const items = ref<ScheduledJob[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const runs = ref<ScheduledRun[]>([])
  const runsLoading = ref(false)
  const runsError = ref<string | null>(null)
  const nextCursor = ref<number | null>(null)
  const saving = ref(false)
  const currentProjectId = ref<number | null>(null)
  const schedulesAt = ref<number | null>(null)
  const runsAt = ref<number | null>(null)
  const loadMoreFailed = ref(false)

  function clearSchedules() {
    items.value = []
    schedulesAt.value = null
    loading.value = false
    error.value = null
  }
  function clearRuns() {
    runs.value = []
    runsAt.value = null
    nextCursor.value = null
    runsError.value = null
    runsLoading.value = false
    loadMoreFailed.value = false
  }
  // List and history share a project generation, with independent pending states.
  const requests = createProjectRequestGate(projectId => {
    clearSchedules()
    clearRuns()
    currentProjectId.value = projectId
  })
  function denied(cause: unknown) {
    return cause instanceof ApiError && [401, 403, 404].includes(cause.status)
  }

  function applyUsage(updates?: UsageProjection): void {
    if (!updates) return
    const tasks = new Map(updates.tasks.map(task => [task.key, task]))
    for (const row of runs.value) {
      // Linked child tasks cannot replace a request-owned main thread's usage.
      if (row.native_execution) continue
      const task = row.task_key ? tasks.get(row.task_key) : undefined
      if (task) {
        row.agent_stats = task.agent_stats ?? null
        row.active_execution = task.active_execution ?? null
        row.work_duration = task.work_duration ?? null
      }
    }
  }

  async function refreshRuns(projectId: number, more = false): Promise<boolean> {
    const request = requests.begin(projectId, 'runs')
    const checkpoint = usageCheckpoint()
    const cursor = more ? nextCursor.value : null
    runsLoading.value = true
    try {
      const page = await callOperation<components['schemas']['Page_ScheduledRunOut_']>('schedule.runs', {
        project_id: projectId, limit: 50, ...(cursor == null ? {} : { after_id: cursor }),
      })
      if (!request.isCurrent() || currentProjectId.value !== projectId) return false
      const rows = page.items ?? []
      if (rows.some(row => row.project_id !== projectId)) {
        clearRuns()
        runsError.value = 'Run history belongs to another project. Refresh to retry.'
        return false
      }
      runsError.value = null
      runsAt.value = Date.now()
      loadMoreFailed.value = false
      runs.value = cursor != null ? [...runs.value, ...rows.filter(row => !runs.value.some(old => old.request_id === row.request_id))] : rows
      nextCursor.value = page.next_cursor ?? null
      applyUsage(usageAfter(projectId, checkpoint))
      return true
    } catch (err) {
      if (!request.isCurrent()) return false
      if (denied(err)) clearRuns()
      else loadMoreFailed.value = cursor != null
      runsError.value = formatApiError(err, 'Failed to load runs')
      return false
    } finally {
      request.finish()
      if (request.isCurrent()) runsLoading.value = false
    }
  }

  async function mutate(projectId: number, operation: string, args: Record<string, unknown>): Promise<void> {
    if (saving.value) return
    const ownsScope = requests.captureScope(projectId)
    saving.value = true
    try {
      await callOperation(operation, { project_id: projectId, ...args })
      if (ownsScope()) await refresh(projectId)
    } catch (cause) {
      if (ownsScope() && denied(cause)) {
        requests.invalidateOperation('list')
        clearSchedules()
        error.value = formatApiError(cause)
      }
      throw cause
    } finally { saving.value = false }
  }

  const save = (projectId: number, configuration: ScheduleConfiguration) => mutate(projectId, 'schedule.set', configuration)
  const toggle = (projectId: number, jobId: number, enabled: boolean) => mutate(projectId, 'schedule.toggle', { job_id: jobId, enabled })
  const remove = (projectId: number, jobId: number) => mutate(projectId, 'schedule.remove', { job_id: jobId })

  async function refresh(projectId: number): Promise<void> {
    const request = requests.begin(projectId, 'list')
    loading.value = true
    try {
      const rows = await apiFetch<ScheduledJob[]>(`/api/v1/projects/${projectId}/schedules`)
      if (!request.isCurrent()) return
      if (!Array.isArray(rows) || rows.some(row => row.project_id !== projectId)) {
        clearSchedules()
        error.value = 'Automations could not be verified for this project.'
        return
      }
      items.value = rows
      schedulesAt.value = Date.now()
      error.value = null
    } catch (err) {
      if (request.isCurrent()) {
        if (denied(err)) clearSchedules()
        error.value = formatApiError(err, 'Failed to load automations')
      }
    } finally {
      request.finish()
      if (request.isCurrent()) loading.value = false
    }
  }

  function reset(): void {
    requests.invalidate()
    clearSchedules()
    clearRuns()
    currentProjectId.value = null
  }

  return {
    items,
    loading,
    error,
    currentProjectId,
    refresh,
    runs, runsLoading, runsError, nextCursor, saving,
    schedulesAt, runsAt, loadMoreFailed,
    refreshRuns, applyUsage, save, toggle, remove,
    reset,
  }
})
