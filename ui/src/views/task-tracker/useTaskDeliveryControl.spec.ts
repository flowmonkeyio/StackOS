import { ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TaskDeliveryStateOutAllowed_actions as Action, TaskDeliveryStateOutStatus as Status } from '@/api'
import { callOperation } from '@/lib/operations'
import { ApiError } from '@/lib/client'
import type { TrackerTask } from '@/lib/task-tracker/types'
import { useTaskDeliveryControl } from './useTaskDeliveryControl'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))

function setup() {
  const task = {
    id: 2, project_id: 1, key: 'build', title: 'Build', status: 'in-progress',
    delivery: { status: Status.running, handoff_id: 'a'.repeat(32), allowed_actions: [Action.pause, Action.take_over] },
  } as TrackerTask
  const tasks = ref([task])
  const refresh = vi.fn(async () => true)
  const currentScope = vi.fn(() => true)
  const control = useTaskDeliveryControl({ tasks, projectId: 1, currentScope, refresh })
  const select = (name: Action) => control.items(tasks.value[0]).find(item => item.key === name)!.onSelect!()
  return { task, tasks, refresh, currentScope, control, select }
}

describe('Task delivery confirmation', () => {
  beforeEach(() => vi.resetAllMocks())

  it.each([
    [Status.running, Action.take_over, /stop automated delivery.*Manual control.*terminal/],
    [Status.paused, Action.take_over, /Reserve the working directory.*Manual control/],
    [Status.pausing, Action.take_over, /still be running.*Manual control/],
    [Status.pausing, Action.pause, /Retry the pause/],
    [Status.manual, Action.pause, /terminal.*releases the working directory/],
    [Status.manual, Action.resume, /terminal.*queue/],
    [Status.paused, Action.resume, /^StackOS will queue/],
  ] as const)('explains the consequence from %s for %s', (status, action, expected) => {
    const { tasks, control, select } = setup()
    const delivery = tasks.value[0]!.delivery!
    delivery.status = status
    delivery.allowed_actions = [action]
    select(action)
    expect(control.prompt.value?.description).toMatch(expected)
    expect(callOperation).not.toHaveBeenCalled()
  })

  it('offers only projected actions for a current project task with an identified handoff', async () => {
    const { task, tasks, control, select } = setup()
    expect(control.items({ ...task, project_id: 2 })).toEqual([])
    expect(control.items({ ...task, status: 'failed' })).toEqual([])
    expect(control.items({ ...task, delivery: { ...task.delivery!, handoff_id: null } })).toEqual([])
    expect(control.items({ ...task, delivery: { ...task.delivery!, allowed_actions: [] } })).toEqual([])
    for (const next of [
      { handoff_id: 'b'.repeat(32) }, { status: Status.pausing }, { allowed_actions: [Action.take_over] },
    ]) {
      tasks.value = [task]
      select(Action.pause)
      tasks.value = [{ ...task, delivery: { ...task.delivery!, ...next } }]
      expect(control.issue.value).toContain('Delivery changed')
      await control.confirm()
    }
    expect(callOperation).not.toHaveBeenCalled()
  })

  it('does not submit twice or declare a takeover while retirement remains unconfirmed', async () => {
    const { tasks, control, refresh, select } = setup()
    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Worker exiting', 409, null))
    refresh.mockImplementationOnce(async () => {
      tasks.value[0]!.delivery!.status = Status.pausing
      return true
    })
    select(Action.take_over)
    await Promise.all([control.confirm(), control.confirm()])
    expect(callOperation).toHaveBeenCalledOnce()
    expect(refresh).toHaveBeenCalledOnce()
    expect(control.issue.value).toContain('has not confirmed')
    control.close()
    select(Action.pause)
    expect(control.selected.value?.status).toBe('pausing')
  })

  it('reports uncertainty if the result cannot be read, without reissuing a write', async () => {
    const { control, refresh, select } = setup()
    vi.mocked(callOperation).mockResolvedValue({ data: { task_key: 'build', status: 'paused', handoff_id: 'b'.repeat(32) } })
    refresh.mockResolvedValueOnce(false)
    select(Action.pause)
    await control.confirm()
    expect(control.issue.value).toContain('could not be refreshed')
    await control.confirm()
    expect(callOperation).toHaveBeenCalledOnce()
  })

  it('drops late results after the project scope retires', async () => {
    const { control, currentScope, refresh, select } = setup()
    vi.mocked(callOperation).mockRejectedValueOnce(new Error('late failure'))
    select(Action.pause)
    const submitted = control.confirm()
    currentScope.mockReturnValue(false)
    control.retire()
    await submitted
    expect(control.issue.value).toBe('')
    expect(control.selected.value).toBeNull()
    expect(refresh).not.toHaveBeenCalled()
  })
})
