import { computed, reactive, ref } from 'vue'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { isAutomaticDeliveryTask } from '@/lib/task-tracker/delivery'
import type { TrackerTask } from '@/lib/task-tracker/types'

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

const pendingRuns = reactive(new Set<string>())
const selected = ref<RunAbortTarget | null>(null)
const open = ref(false)
const error = ref<string | null>(null)
const outcome = ref<string | null>(null)
type CurrentRun = () => RunAbortTarget | null
interface AbortPrompt {
  current: CurrentRun
  refresh: () => void
  retryStop: boolean
}
let prompt: AbortPrompt | null = null
const key = computed(() => selected.value ? `${selected.value.projectId}:${selected.value.runPlanId}` : '')
const pending = computed(() => pendingRuns.has(key.value))

export function canAbortRun(target: RunAbortTarget | null): target is RunAbortTarget {
  return !!target && !['aborted', 'failed', 'complete', 'completed', 'skipped'].includes(target.status)
}

export function useRunAbort() {
  function show(current: CurrentRun, refresh: () => void) {
    const target = current()
    if (!canAbortRun(target) || pending.value || pendingRuns.has(`${target.projectId}:${target.runPlanId}`)) return
    prompt = { current, refresh, retryStop: false }
    selected.value = { ...target }
    error.value = null
    outcome.value = null
    open.value = true
  }
  function retire(current?: CurrentRun) {
    if (current && current !== prompt?.current) return
    prompt = null
    selected.value = null
    open.value = false
    error.value = null
    outcome.value = null
  }
  function reconcile(current: CurrentRun) {
    if (!prompt || prompt.current !== current) return
    const next = current()
    const target = selected.value
    // A confirmed abort can report its outcome. Only an unconfirmed managed
    // stop may be retried after the daemon already marked this run aborted.
    const retainAborted = next?.status === 'aborted' && (outcome.value || prompt.retryStop)
    if (!next || next.projectId !== target?.projectId || next.runPlanId !== target.runPlanId ||
      next.automated !== target.automated || (!canAbortRun(next) && !retainAborted)) {
      retire(current)
    } else if (next.title !== target.title || next.status !== target.status) {
      selected.value = { ...next }
    }
  }
  function close() { if (!pending.value) retire() }
  async function abort(): Promise<boolean> {
    if (!prompt || !open.value || outcome.value || pending.value) return false
    const submission = prompt
    reconcile(submission.current)
    const target = selected.value
    if (!target) return false
    const requestKey = key.value
    pendingRuns.add(requestKey)
    error.value = null
    outcome.value = null
    try {
      const response = await callOperation<{ data: { cancellation: { status: string } } }>('runPlan.abort', {
        project_id: target.projectId, run_plan_id: target.runPlanId,
        reason: 'Aborted by operator from the local console.', actor: 'local-console',
      })
      if (prompt !== submission) return false
      outcome.value = response.data.cancellation.status === 'managed_stopped'
        ? 'Run aborted. Its StackOS-owned automated work stopped.'
        : 'Run aborted. No managed invocation was stopped. External agent sessions remain open.'
      return true
    } catch (err) {
      if (prompt !== submission) return false
      submission.retryStop = target.automated && err instanceof ApiError && err.status === 409
      error.value = formatApiError(err, 'Abort failed. Retry to check this run again.')
      return false
    } finally {
      pendingRuns.delete(requestKey)
      // Canonical state may already be aborted after an unconfirmed stop.
      if (prompt === submission) submission.refresh()
    }
  }
  return { selected, open, pending, error, outcome, abort, show, close, reconcile, retire }
}
