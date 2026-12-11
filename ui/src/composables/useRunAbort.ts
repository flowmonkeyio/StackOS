import { computed, reactive, ref } from 'vue'
import { getActivePinia } from 'pinia'
import type { components } from '@/api'
import { callOperation } from '@/lib/operations'
import { formatApiError } from '@/lib/client'
import { isAutomaticDeliveryTask } from '@/lib/task-tracker/delivery'
import type { TrackerTask } from '@/lib/task-tracker/types'
import { useAuthStore } from '@/stores/auth'

type RunPlanAbortResponse = components['schemas']['WriteEnvelope_RunPlanAbortOut_']

export interface RunAbortTarget {
  projectId: number
  runPlanId: number
  title: string
  status: string
  automated: boolean
}

export function taskRunAbortTarget(task?: TrackerTask | null): RunAbortTarget | null {
  const id = task?.source_json?.run_plan_id
  if (!task || task.source_kind !== 'workflow' || typeof id !== 'number' || !Number.isSafeInteger(id) || id <= 0) return null
  return { projectId: task.project_id, runPlanId: id, title: task.title, status: task.status, automated: isAutomaticDeliveryTask(task) }
}

function readAuth() {
  return getActivePinia() ? useAuthStore() : null
}

function captureAuthIdentity(): string {
  const auth = readAuth()
  if (!auth) return 'standalone'
  if (auth.mode !== 'server') return `standalone:${auth.mode}`
  const hasActiveSession = auth.state.kind === 'ready' || auth.state.kind === 'renewing'
  return JSON.stringify([auth.mode, hasActiveSession, auth.environmentId, auth.userId, auth.csrfToken])
}

const pendingRuns = reactive(new Set<string>())
const selected = ref<RunAbortTarget | null>(null)
const open = ref(false)
const error = ref<string | null>(null)
const outcome = ref<string | null>(null)
let refresh: () => void = () => {}
let generation = 0
const key = computed(() => selected.value ? `${selected.value.projectId}:${selected.value.runPlanId}` : '')
const pending = computed(() => pendingRuns.has(key.value))
export function useRunAbort() {
  function show(target: RunAbortTarget, reload: () => void) {
    if (pending.value) return
    selected.value = { ...target }
    refresh = reload
    error.value = null
    outcome.value = null
    open.value = true
  }
  function close() { if (!pending.value) open.value = false }
  function reset() {
    generation += 1
    pendingRuns.clear()
    selected.value = null
    open.value = false
    error.value = null
    outcome.value = null
    refresh = () => {}
  }
  async function abort(): Promise<boolean> {
    const target = selected.value
    if (!target || pending.value) return false
    const requestKey = key.value
    const requestGeneration = generation
    const auth = readAuth()
    const isServer = auth?.mode === 'server'
    const authIdentity = captureAuthIdentity()
    const requestRefresh = refresh
    const stillCurrent = () =>
      generation === requestGeneration && captureAuthIdentity() === authIdentity
    pendingRuns.add(requestKey)
    error.value = null
    outcome.value = null
    try {
      const payload = isServer
        ? {
            project_id: target.projectId,
            run_plan_id: target.runPlanId,
            reason: 'Aborted by operator.',
          }
        : {
            project_id: target.projectId,
            run_plan_id: target.runPlanId,
            reason: 'Aborted by operator from the local console.',
            actor: 'local-console',
          }
      const response = await callOperation<RunPlanAbortResponse>('runPlan.abort', payload)
      if (!stillCurrent()) return false
      outcome.value = response.data.cancellation.status === 'managed_stopped'
        ? 'Run aborted. Its StackOS-owned automated work stopped.'
        : 'Run aborted. No managed invocation was stopped. External agent sessions remain open.'
      return true
    } catch (err) {
      if (!stillCurrent()) return false
      error.value = formatApiError(err, 'Abort failed. Retry to check this run again.')
      return false
    } finally {
      if (generation === requestGeneration) pendingRuns.delete(requestKey)
      // Canonical state may already be aborted after an unconfirmed stop.
      if (stillCurrent()) requestRefresh()
    }
  }
  return { selected, open, pending, error, outcome, abort, show, close, reset }
}
