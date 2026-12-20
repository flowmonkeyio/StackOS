import { computed, ref, shallowRef, type Ref } from 'vue'
import type { DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { DeliveryAction, TaskDeliveryState } from '@/lib/task-tracker/delivery'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import type { TrackerTask } from '@/lib/task-tracker/types'

const actions = {
  pause: { label: 'Pause delivery', icon: 'pause', description: 'Stop automated work on this task and keep its progress. Delivery stays paused until you resume it.' },
  take_over: { label: 'Take over', icon: 'user', description: 'Stop automated work on this task. Once Manual control appears, you can continue with your main agent in the terminal.' },
  resume: { label: 'Resume delivery', icon: 'arrow-right', description: 'Return remaining work to the automated queue. Finish any manual work in your terminal before continuing.' },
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

// The server decides which transitions are available. Bind confirmation to
// exactly the handoff shown, even when the index refreshes under the dialog.
export function useTaskDeliveryControl(options: {
  tasks: Readonly<Ref<TrackerTask[]>>
  projectId: number
  currentScope: () => boolean
  refresh: () => Promise<boolean>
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
  const issue = computed(() => error.value || (stale.value ? 'Delivery changed. Check the current task before choosing an action again.' : ''))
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
    if (!pending.value) retire()
  }
  async function confirm() {
    const target = selected.value
    if (!target || pending.value || !options.currentScope()) return
    if (issue.value) return close()
    const { action, key, handoff, status } = target
    const args = {
      project_id: options.projectId, task_key: key, expected_handoff_id: handoff, expected_status: status,
      reason: `${actions[action].label} requested from the local console.`, idempotency_key: crypto.randomUUID(),
    }
    pending.value = true
    let receipt: Receipt['data'] | undefined
    try {
      const result = action === 'pause' ? await callOperation<Receipt>('tracker.pauseDelivery', args)
        : action === 'take_over' ? await callOperation<Receipt>('tracker.takeOverDelivery', args)
          : await callOperation<Receipt>('tracker.resumeDelivery', args)
      if (result.data?.task_key === key && result.data.handoff_id) receipt = result.data
    } catch (cause) {
      if (selected.value === target) error.value = cause instanceof ApiError ? formatApiError(cause) : 'The request could not be confirmed. Check the current task before trying again.'
    }
    // An uncertain response can follow a committed change. Read instead of retrying.
    const refreshed = selected.value === target && options.currentScope() && await options.refresh().catch(() => false)
    pending.value = false
    if (!options.currentScope() || selected.value !== target) return
    const latest = current(target)?.delivery
    if (!refreshed) error.value = 'The task could not be refreshed. Use Refresh to check delivery before taking further action.'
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
    if (!target) return null
    if (target.action === 'pause' && target.status === 'manual') {
      return { label: actions.pause.label, description: 'Finish any manual work in your terminal first. Automated delivery stays off until you resume it.' }
    }
    return actions[target.action]
  })
  return { selected, prompt, issue, pending, items, confirm, close, retire }
}
