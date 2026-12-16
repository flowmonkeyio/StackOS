import { computed, nextTick, onBeforeUnmount, provide, reactive, ref, type InjectionKey, type Ref } from 'vue'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { isAutomaticDeliveryTask } from '@/lib/task-tracker/delivery'
import type { TrackerTask } from '@/lib/task-tracker/types'

export interface RunAbortTarget {
  projectId: number
  runPlanId: number
  taskKey?: string
  taskId?: number
  title: string
  status: string
  automated: boolean
}

export function taskRunAbortTarget(task?: TrackerTask | null): RunAbortTarget | null {
  const id = task?.source_json?.run_plan_id
  if (!task || task.source_kind !== 'workflow' || typeof id !== 'number' || !Number.isSafeInteger(id) || id <= 0) return null
  return { projectId: task.project_id, runPlanId: id, taskKey: task.key, taskId: task.id, title: task.title, status: task.status, automated: isAutomaticDeliveryTask(task) }
}

const pendingRuns = reactive(new Set<string>())
const selected = ref<RunAbortTarget | null>(null)
const open = ref(false)
const error = ref<string | null>(null)
const outcome = ref<string | null>(null)
const retryStop = ref(false)
type CurrentRun = () => RunAbortTarget | null
interface AbortOwner {
  current: CurrentRun
  refresh: () => void
  restoreFocus?: () => void
}
interface AbortPrompt extends AbortOwner {
  page: AbortOwner | null
}
export const runAbortPageKey: InjectionKey<AbortOwner> = Symbol('run-abort-page')

/** Board rows can move or be filtered out as soon as the daemon commits
 * the abort. The page's unfiltered index still owns the exact same run. */
export function provideTaskRunAbort(tasks: Readonly<Ref<TrackerTask[]>>, refresh: () => void, restoreFocus: () => void) {
  const { reconcile, retire } = useRunAbort()
  const current = () => {
    const target = selected.value
    return target && taskRunAbortTarget(tasks.value.find(task => task.key === target.taskKey && task.id === target.taskId))
  }
  provide(runAbortPageKey, { current, refresh, restoreFocus })
  onBeforeUnmount(() => retire(current))
  return () => reconcile(current)
}

function unconfirmedStop(err: unknown, target: RunAbortTarget) {
  if (!target.automated || !(err instanceof ApiError) || err.status !== 409) return false
  const data = err.data as { run_plan_id?: number; project_id?: number; status?: string; cancellation?: { status?: string } } | undefined
  return data?.run_plan_id === target.runPlanId && (data.project_id === undefined || data.project_id === target.projectId)
    && data.status === 'aborted' && data.cancellation?.status === 'stop_unconfirmed'
}

let prompt: AbortPrompt | null = null
const key = computed(() => selected.value ? `${selected.value.projectId}:${selected.value.runPlanId}` : '')
const pending = computed(() => pendingRuns.has(key.value))

export function canAbortRun(target: RunAbortTarget | null): target is RunAbortTarget {
  return !!target && !['aborted', 'failed', 'complete', 'completed', 'skipped'].includes(target.status)
}

export function useRunAbort() {
  function show(current: CurrentRun, refresh: () => void, page: AbortOwner | null) {
    const target = current()
    if (!canAbortRun(target) || pending.value || pendingRuns.has(`${target.projectId}:${target.runPlanId}`)) return
    prompt = { current, refresh, page }
    retryStop.value = false
    selected.value = { ...target }
    error.value = null
    outcome.value = null
    open.value = true
    if (page) reconcile(page.current)
  }
  function retire(current?: CurrentRun) {
    if (current && current !== prompt?.current) return
    const restoreFocus = prompt?.page?.restoreFocus
    prompt = null
    selected.value = null
    open.value = false
    error.value = null
    outcome.value = null
    retryStop.value = false
    if (restoreFocus) void nextTick(() => {
      if (!open.value && (document.activeElement === document.body || document.activeElement?.closest('[inert]'))) restoreFocus()
    })
  }
  function reconcile(current: CurrentRun) {
    if (!prompt || (prompt.current !== current && prompt.page?.current !== current)) return
    const next = current()
    const target = selected.value
    // A confirmed abort can report its outcome. Only an unconfirmed managed
    // stop may be retried after the daemon already marked this run aborted.
    const retainAborted = next?.status === 'aborted' && (pending.value || outcome.value || retryStop.value)
    if (!next || next.projectId !== target?.projectId || next.runPlanId !== target.runPlanId ||
      next.taskKey !== target.taskKey || next.taskId !== target.taskId ||
      next.automated !== target.automated || (!canAbortRun(next) && !retainAborted)) {
      retire()
    } else if (next.title !== target.title || next.status !== target.status) {
      selected.value = { ...next }
    }
  }
  function close() { if (!pending.value) retire() }
  async function abort(): Promise<boolean> {
    if (!prompt || !open.value || outcome.value || pending.value) return false
    const submission = prompt
    reconcile(submission.current)
    if (submission.page) {
      // After submission a moved row's unmount must not discard the response
      // or invoke a refresh callback on a departed component.
      submission.current = submission.page.current
      submission.refresh = submission.page.refresh
      reconcile(submission.current)
    }
    const target = selected.value
    if (!target) return false
    const requestKey = key.value
    pendingRuns.add(requestKey)
    error.value = null
    outcome.value = null
    try {
      const response = await callOperation<{ data: { id?: number; project_id?: number; status?: string; cancellation: { status: string } } }>('runPlan.abort', {
        project_id: target.projectId, run_plan_id: target.runPlanId,
        reason: 'Aborted by operator from the local console.', actor: 'local-console',
      })
      if (prompt !== submission) return false
      const { id, project_id, status } = response.data
      if ((id !== undefined && id !== target.runPlanId) || (project_id !== undefined && project_id !== target.projectId)
        || (status !== undefined && status !== 'aborted')) {
        retire()
        return false
      }
      retryStop.value = false
      outcome.value = response.data.cancellation.status === 'managed_stopped'
        ? 'StackOS-owned automated work stopped.'
        : 'No managed invocation was stopped. External agent sessions remain open.'
      return true
    } catch (err) {
      if (prompt !== submission) return false
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
        retire()
        submission.refresh()
        return false
      }
      retryStop.value = unconfirmedStop(err, target)
      error.value = formatApiError(err, 'Abort failed. Retry to check this run again.')
      return false
    } finally {
      pendingRuns.delete(requestKey)
      // Canonical state may already be aborted after an unconfirmed stop.
      if (prompt === submission) {
        reconcile(submission.current)
        submission.refresh()
      }
    }
  }
  return { selected, open, pending, error, outcome, retryStop, abort, show, close, reconcile, retire }
}
