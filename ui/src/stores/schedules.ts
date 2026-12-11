// Project schedule setup and actual execution projection. Usage stays backend-owned.

import { ref } from 'vue'
import { defineStore } from 'pinia'

import { ApiError } from '@/lib/client'
import { useAuthStore } from '@/stores/auth'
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
  const uncertain = ref(false)
  const stale = ref(false)
  const reconciliation = ref<string | null>(null)
  const accessDenied = ref(false)
  let intent: { operation: string; args: Record<string, unknown> } | null = null
  const generation = ref(0)
  const currentProjectId = ref<number | null>(null)
  const requests = createProjectRequestGate((projectId) => {
    items.value = []
    runs.value = []
    nextCursor.value = null
    runsError.value = null
    runsLoading.value = false
    error.value = null
    saving.value = false
    uncertain.value = false
    stale.value = false
    intent = null
    reconciliation.value = null
    generation.value++
    accessDenied.value = false
    currentProjectId.value = projectId
  })
  const runRequests = createProjectRequestGate()
  const auth = useAuthStore()
  const identity = () => JSON.stringify([auth.environmentId, auth.userId, auth.csrfToken, auth.hasActiveSession])
  let currentIdentity = identity()
  auth.$subscribe(() => {
    const next = identity()
    if (next !== currentIdentity) { currentIdentity = next; reset() }
  }, { flush: 'sync', detached: true })
  const authorityLost = (err: unknown) => err instanceof ApiError && [401, 403, 404].includes(err.status)
  function retireAuthority(err: unknown): boolean {
    if (!authorityLost(err)) return false
    reset()
    accessDenied.value = true
    error.value = 'Project access is unavailable. Return to projects or refresh to check access.'
    return true
  }
  function matchesIntent(): boolean {
    if (!intent) return false
    const { operation, args } = intent
    const row = operation === 'schedule.set' ? items.value.find(item => item.kind === args.kind) : items.value.find(item => item.id === args.job_id)
    if (operation === 'schedule.remove') return !row
    if (!row) return false
    if (operation === 'schedule.toggle') return row.enabled === args.enabled
    const normalize = (value: unknown): unknown => {
      if (Array.isArray(value)) return value.map(normalize)
      if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).filter(([, v]) => v !== null && v !== undefined).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => [k, normalize(v)]))
      return value ?? null
    }
    return Object.entries(args).every(([key, value]) => JSON.stringify(normalize(row[key as keyof ScheduledJob])) === JSON.stringify(normalize(value)))
  }
  function capture(projectId?: number): () => boolean {
    if (projectId !== undefined && currentProjectId.value !== projectId) requests.begin(projectId, 'scope', { trackPending: false }).finish()
    const stamp = generation.value
    const owner = identity()
    return () => stamp === generation.value && owner === identity()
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

  async function refreshRuns(projectId: number, more = false): Promise<void> {
    if (currentProjectId.value !== projectId) {
      // Establish the shared scope and discard any prior project's rows.
      const scope = requests.begin(projectId, 'scope', { trackPending: false })
      scope.finish()
    }
    const request = runRequests.begin(projectId, 'runs')
    const currentScope = capture()
    const checkpoint = usageCheckpoint()
    const cursor = more ? nextCursor.value : null
    runsLoading.value = true
    runsError.value = null
    try {
      const page = await callOperation<components['schemas']['Page_ScheduledRunOut_']>('schedule.runs', {
        project_id: projectId, limit: 50, ...(cursor == null ? {} : { after_id: cursor }),
      })
      if (!request.isCurrent() || currentProjectId.value !== projectId) return
      if (!Array.isArray(page.items) || page.items.some(row => row.project_id !== undefined && row.project_id !== projectId)) throw new Error('Invalid run history. Refresh to retry.')
      const rows = page.items
      runs.value = more ? [...runs.value, ...rows.filter(row => !runs.value.some(old => old.request_id === row.request_id))] : rows
      nextCursor.value = page.next_cursor ?? null
      applyUsage(usageAfter(projectId, checkpoint))
    } catch (err) {
      if (request.isCurrent() && currentProjectId.value === projectId) {
        if (retireAuthority(err)) return
        runsError.value = err instanceof Error ? err.message : 'Failed to load runs'
      }
    } finally {
      const pending = request.finish()
      if (currentScope() && currentProjectId.value === projectId) runsLoading.value = pending
    }
  }

  async function mutate(projectId: number, operation: string, args: Record<string, unknown>): Promise<void> {
    if (saving.value || uncertain.value) throw new Error('The result could not be confirmed. Refresh automations before making another change.')
    if (currentProjectId.value !== projectId) {
      requests.begin(projectId, 'scope', { trackPending: false }).finish()
    }
    const current = capture()
    intent = { operation, args: JSON.parse(JSON.stringify(args)) }
    saving.value = true
    reconciliation.value = null
    try {
      const result = await callOperation<{ project_id: number; data: ScheduledJob & { job_id?: number; removed?: boolean } }>(operation, { project_id: projectId, ...args })
      if (!current()) throw new Error('Automation context changed. Reopen it from the current project.')
      if (!result || result.project_id !== projectId || result.data?.project_id !== projectId
        || (operation === 'schedule.set' ? result.data.kind !== args.kind
          : operation === 'schedule.remove' ? result.data.job_id !== args.job_id || result.data.removed !== true
            : result.data.id !== args.job_id || result.data.enabled !== args.enabled)) throw new Error('The automation response could not be confirmed.')
      await refresh(projectId, false)
      if (!current()) throw new Error('Automation context changed. Reopen it from the current project.')
      if (error.value) throw new Error(error.value)
      if (!matchesIntent()) throw new Error('Saved state differs. Review the refreshed automations.')
      intent = null
    } catch (err) {
      if (current()) {
        if (!retireAuthority(err) && !(err instanceof ApiError && [400, 409, 412, 422].includes(err.status))) uncertain.value = true
      }
      throw err
    } finally { if (current()) saving.value = false }
  }

  const save = (projectId: number, configuration: ScheduleConfiguration) => mutate(projectId, 'schedule.set', configuration)
  const toggle = (projectId: number, jobId: number, enabled: boolean) => mutate(projectId, 'schedule.toggle', { job_id: jobId, enabled })
  const remove = (projectId: number, jobId: number) => mutate(projectId, 'schedule.remove', { job_id: jobId })

  async function refresh(projectId: number, reconcile = true): Promise<void> {
    const request = requests.begin(projectId, 'list')
    const currentScope = capture()
    loading.value = true
    error.value = null
    try {
      const page = await callOperation<{ items: ScheduledJob[] }>('schedule.list', { project_id: projectId })
      const rows = page.items
      if (!request.isCurrent()) return
      if (!Array.isArray(rows) || rows.some(row => row.project_id !== projectId)) throw new Error('Invalid automation list. Refresh to retry.')
      items.value = rows
      stale.value = false
      if (reconcile && !saving.value && uncertain.value) {
        reconciliation.value = matchesIntent() ? 'The current server state matches the submitted change. This confirms state, not which actor wrote it.' : 'The current server state differs from the submitted change. Review it before making another change.'
        uncertain.value = false
        intent = null
      }
    } catch (err) {
      if (request.isCurrent()) {
        if (retireAuthority(err)) return
        stale.value = items.value.length > 0
        error.value = err instanceof Error ? err.message : 'failed to load schedules'
      }
    } finally {
      const pending = request.finish()
      if (currentScope()) loading.value = pending
    }
  }

  function reset(): void {
    generation.value++
    requests.invalidate()
    runRequests.invalidate()
    items.value = []
    loading.value = false
    error.value = null
    runs.value = []
    nextCursor.value = null
    runsLoading.value = false
    runsError.value = null
    currentProjectId.value = null
    saving.value = false
    uncertain.value = false
    stale.value = false
    intent = null
    reconciliation.value = null
    accessDenied.value = false
  }

  return {
    items,
    loading,
    error,
    currentProjectId,
    refresh,
    runs, runsLoading, runsError, nextCursor, saving,
    refreshRuns, applyUsage, save, toggle, remove, uncertain, stale, reconciliation, capture, accessDenied, retireAuthority,
    reset,
  }
})
