import { computed, nextTick, ref, shallowRef, type Ref } from 'vue'
import type { DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { randomUUID } from '@/lib/uuid'
import type { DeliveryAction, TaskDeliveryState } from '@/lib/task-tracker/delivery'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import type { TrackerTask } from '@/lib/task-tracker/types'

const actions = {
  pause: { label: 'Pause delivery', icon: 'pause', progress: 'Pausing delivery…' },
  take_over: { label: 'Take over', icon: 'terminal', progress: 'Transferring control…' },
  resume: { label: 'Resume delivery', icon: 'runs', progress: 'Resuming delivery…' },
}

interface Selection {
  action: DeliveryAction
  id: number
  key: string
  title: string
  handoff: string
  status: TaskDeliveryState['status']
}
type Receipt = { data: { task_key: string; status: string; handoff_id: string } }

function consequence({ action, status }: Selection) {
  if (action === 'resume') {
    return status === 'manual'
      ? 'Finish your work in the terminal first. StackOS will queue the remaining work for automated delivery.'
      : 'StackOS will queue the remaining work for automated delivery.'
  }
  if (action === 'pause') {
    if (status === 'manual') return 'Finish your work in the terminal first. Pausing releases the working directory and keeps automation off.'
    if (status === 'pausing') return 'Retry the pause. Wait for Paused before using the working directory for another task.'
    return 'Stop automated work and keep the task’s recorded progress. You can resume delivery or take over later.'
  }
  if (status === 'paused') return 'Reserve the working directory for this task. Wait for Manual control before continuing in your terminal.'
  if (status === 'pausing') return 'The worker may still be running. Retry the transfer and wait for Manual control before continuing in your terminal.'
  return 'StackOS will stop automated delivery. Wait for Manual control before continuing in your terminal.'
}

// The server decides which transitions are available. Bind confirmation to
// exactly the handoff shown, even when the index refreshes under the dialog.
export function useTaskDeliveryControl(options: {
  tasks: Readonly<Ref<TrackerTask[]>>
  projectId: number
  currentScope: () => boolean
  refresh: () => Promise<boolean>
  restoreFocus?: () => void
}) {
  const selected = shallowRef<Selection | null>(null)
  const pending = ref(false)
  const error = ref('')
  function current(target: Selection) {
    return options.tasks.value.find(task => task.project_id === options.projectId && task.id === target.id && task.key === target.key)
  }
  const stale = computed(() => {
    const target = selected.value
    if (!target || pending.value) return false
    const task = current(target)
    return !task || isTerminalTrackerStatus(task.status) || task.delivery?.handoff_id !== target.handoff ||
      task.delivery.status !== target.status || !task.delivery.allowed_actions?.includes(target.action)
  })
  const issue = computed(() => pending.value ? '' : error.value || (stale.value ? 'Delivery changed. Check the current task before choosing an action again.' : ''))
  function items(task?: TrackerTask | null): DropdownItem[] {
    const delivery = task?.delivery
    const handoff = delivery?.handoff_id
    if (!task || task.project_id !== options.projectId || isTerminalTrackerStatus(task.status) || !handoff || !Array.isArray(delivery.allowed_actions)) return []
    return delivery.allowed_actions.filter(action => Object.hasOwn(actions, action)).map(action => ({
      key: action, label: actions[action].label, icon: actions[action].icon, disabled: pending.value,
      onSelect() {
        if (selected.value || !options.currentScope()) return
        selected.value = { action, handoff, status: delivery.status, id: task.id, key: task.key, title: task.title }
      },
    }))
  }
  function retire() {
    selected.value = null
    error.value = ''
  }
  function close() {
    if (pending.value || !selected.value) return
    retire()
    // If the menu disappears, the parent modal can reclaim focus on its frame.
    if (options.restoreFocus) void nextTick(() => {
      const active = document.activeElement
      if (!selected.value && (active === document.body || active?.closest('[inert]') || active?.matches('[role="dialog"][data-route-dialog]'))) options.restoreFocus?.()
    })
  }
  async function confirm() {
    const target = selected.value
    if (!target || pending.value || !options.currentScope()) return
    if (issue.value) return close()
    const { action, key, handoff, status } = target
    const args = {
      project_id: options.projectId, task_key: key, expected_handoff_id: handoff, expected_status: status,
      reason: `${actions[action].label} requested from the local console.`, idempotency_key: randomUUID(),
    }
    pending.value = true
    let receipt: Receipt['data'] | undefined
    try {
      const request = { signal: AbortSignal.timeout(15000) }
      const result = action === 'pause' ? await callOperation<Receipt>('tracker.pauseDelivery', args, request)
        : action === 'take_over' ? await callOperation<Receipt>('tracker.takeOverDelivery', args, request)
          : await callOperation<Receipt>('tracker.resumeDelivery', args, request)
      if (result.data?.task_key === key && result.data.handoff_id) receipt = result.data
    } catch (cause) {
      if (selected.value === target) error.value = cause instanceof ApiError ? formatApiError(cause) : 'The request could not be confirmed. Check the current task before trying again.'
    }
    // An uncertain response can follow a committed change. Read instead of retrying.
    const refreshed = selected.value === target && options.currentScope() && await options.refresh().catch(() => false)
    pending.value = false
    if (!options.currentScope() || selected.value !== target) return
    const latest = current(target)?.delivery
    if (!refreshed) error.value = 'The task could not be refreshed. Retry in task details or refresh Work before continuing.'
    else if (latest?.status === 'pausing') error.value = 'StackOS has not confirmed that automated work stopped. Wait for the worker to exit, then retry from the task menu.'
    else if (!error.value) {
      const expected = action === 'resume' ? ['queued', 'running', 'complete'] : [action === 'pause' ? 'paused' : 'manual']
      if (!receipt || latest?.handoff_id !== receipt.handoff_id || !expected.includes(latest.status) || !expected.includes(receipt.status)) {
        error.value = 'Delivery changed. Check the latest status before continuing.'
      } else close()
    }
  }
  const prompt = computed(() => {
    const target = selected.value
    return target ? { ...actions[target.action], description: consequence(target) } : null
  })
  return { selected, prompt, issue, pending, items, confirm, close, retire }
}
