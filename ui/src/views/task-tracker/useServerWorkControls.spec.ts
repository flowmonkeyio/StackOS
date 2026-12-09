import { mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/client'
import type { TrackerTask } from '@/lib/task-tracker/types'
import { useServerWorkControls, type ConnectedComputer } from './useServerWorkControls'

const callOperation = vi.hoisted(() => vi.fn())
vi.mock('@/lib/operations', () => ({ callOperation }))

const CONN_ID = '11111111-1111-4111-8111-111111111111'

function makeTask(overrides: Partial<TrackerTask> = {}): TrackerTask {
  return {
    id: 1,
    project_id: 7,
    tracker_id: 1,
    key: 'manual-1',
    title: 'Manual task',
    goal: 'Goal',
    description: 'Description',
    status: 'not-started',
    board_column: 'todo',
    priority_key: 'p2',
    lane_key: 'implementation',
    owner: null,
    task_type: 'task',
    order_index: 0,
    source_kind: 'manual',
    source_json: null,
    definition_of_done_json: [],
    constraints_json: [],
    expected_outcomes_json: [],
    completion_evidence_json: null,
    context_json: null,
    metadata_json: null,
    created_by: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    started_at: null,
    completed_at: null,
    ...overrides,
  }
}

function setup(opts: { enabled?: boolean; existingKeys?: string[]; refreshBoardResult?: boolean } = {}) {
  callOperation.mockReset()
  const projectId = ref(7)
  const enabled = ref(opts.enabled ?? true)
  const inScope = ref(true)
  const knownKeys = new Set(opts.existingKeys ?? [])
  const refreshBoard = vi.fn(async () => opts.refreshBoardResult ?? true)
  const refreshTaskDetail = vi.fn(async () => {})
  let controls!: ReturnType<typeof useServerWorkControls>
  const wrapper = mount(
    defineComponent({
      setup() {
        controls = useServerWorkControls({
          projectId,
          enabled: () => enabled.value,
          currentScope: () => inScope.value,
          refreshBoard,
          refreshTaskDetail,
          hasTaskKey: (key) => knownKeys.has(key),
        })
        return () => null
      },
    }),
  )
  return { wrapper, controls, projectId, enabled, inScope, knownKeys, refreshBoard, refreshTaskDetail }
}

afterEach(() => vi.restoreAllMocks())

describe('useServerWorkControls', () => {
  it('lists computers without silently selecting a default and fences late/cross-project responses', async () => {
    const { wrapper, controls, projectId } = setup()
    let resolveLate!: (value: unknown) => void
    callOperation.mockImplementationOnce(() => new Promise((done) => { resolveLate = done }))
    const pending = controls.refreshComputers()
    projectId.value = 8
    resolveLate({
      items: [{ project_id: 7, connection_id: CONN_ID, status: 'authorized', connection_state: 'connected', unresolved_tasks: [] }],
    })
    await pending
    expect(controls.computers.value).toEqual([])
    expect(controls.selectedConnectionId.value).toBe('')

    projectId.value = 7
    const computer: ConnectedComputer = {
      project_id: 7,
      connection_id: CONN_ID,
      status: 'authorized',
      connection_state: 'connected',
      unresolved_tasks: [],
    }
    callOperation.mockResolvedValueOnce({ items: [computer] })
    await controls.refreshComputers()
    expect(controls.computers.value).toEqual([computer])
    expect(controls.selectedConnectionId.value).toBe('')
    expect(controls.computerOptions.value[0]).toEqual({ value: '', label: 'Choose a computer', disabled: false })
    expect(controls.computerOptions.value[1]).toEqual({
      value: CONN_ID,
      label: `${CONN_ID} · Connected`,
      disabled: false,
    })
    wrapper.unmount()
  })

  it('requires explicit computer choice for tracker.startDelivery and refreshes on success', async () => {
    const { wrapper, controls, refreshBoard, refreshTaskDetail } = setup()
    const task = makeTask()
    controls.syncTask(task.key)
    callOperation.mockResolvedValueOnce({
      items: [{ project_id: 7, connection_id: CONN_ID, status: 'authorized', connection_state: 'connected', unresolved_tasks: [] }],
    })
    await controls.refreshComputers()
    expect(await controls.startDelivery(task, [])).toBe(false)
    expect(controls.deliveryError.value).toContain('Choose an authorized computer')
    expect(callOperation).toHaveBeenCalledTimes(1)

    controls.selectedConnectionId.value = CONN_ID
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Delivery queued.' } })
      .mockResolvedValueOnce({ items: [] })
    expect(await controls.startDelivery(task, [])).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      { project_id: 7, task_key: 'manual-1', connection_id: CONN_ID },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(controls.deliveryNotice.value).toBe('Delivery queued.')
    expect(refreshBoard).toHaveBeenCalledTimes(1)
    expect(refreshTaskDetail).toHaveBeenCalledWith('manual-1')
    wrapper.unmount()
  })

  it.each(['inv-123', null] as const)('passes explicit invocation_id=%s, confirmed_stopped=true, and non-empty outcome_note to localRuntime.reconcile', async (invocationId) => {
    const { wrapper, controls, refreshBoard, refreshTaskDetail } = setup()
    const task = makeTask({ status: 'in-progress', board_column: 'stopped' })
    controls.syncTask(task.key)
    callOperation.mockResolvedValueOnce({
      items: [{
        project_id: 7,
        connection_id: CONN_ID,
        status: 'authorized',
        connection_state: 'needs_attention',
        needs_attention: true,
        needed_action: 'Inspect native process and reconcile.',
        unresolved_tasks: [{ task_key: 'manual-1', handoff_id: 'handoff-9', invocation_id: invocationId }],
      }],
    })
    await controls.refreshComputers()
    const unresolved = controls.unresolvedForTask(task)
    expect(unresolved).toHaveLength(1)

    expect(await controls.reconcileOutcome(task, unresolved[0]!, false, 'Checked stopped')).toBe(false)
    expect(await controls.reconcileOutcome(task, unresolved[0]!, true, '   ')).toBe(false)
    expect(callOperation).toHaveBeenCalledTimes(1)

    callOperation
      .mockResolvedValueOnce({ task_key: 'manual-1', connection_id: CONN_ID, reconciled: true })
      .mockResolvedValueOnce({ items: [] })
    expect(await controls.reconcileOutcome(task, unresolved[0]!, true, '  Verified native run stopped cleanly.  ')).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'localRuntime.reconcile',
      {
        project_id: 7,
        connection_id: CONN_ID,
        task_key: 'manual-1',
        handoff_id: 'handoff-9',
        invocation_id: invocationId,
        confirmed_stopped: true,
        outcome_note: 'Verified native run stopped cleanly.',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(refreshBoard).toHaveBeenCalledTimes(1)
    expect(refreshTaskDetail).toHaveBeenCalledWith('manual-1')
    wrapper.unmount()
  })

  it('refreshes the board on uncertain tracker.createTask 5xx/timeout instead of auto-retrying with a new key', async () => {
    const { wrapper, controls, knownKeys, refreshBoard } = setup()
    callOperation.mockRejectedValueOnce(new ApiError('Server unavailable', 503, {}))
    refreshBoard.mockImplementationOnce(async () => {
      knownKeys.add('manual-task-1')
      return true
    })
    const created = await controls.createTask({
      key: 'manual-task-1',
      title: 'Create on server',
      goal: 'Verify uncertain outcome',
      description: '',
      priority_key: 'p1',
      create_default_ticket: true,
    })
    expect(created).toBe(true)
    expect(callOperation).toHaveBeenCalledTimes(1)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.createTask',
      {
        project_id: 7,
        key: 'manual-task-1',
        title: 'Create on server',
        goal: 'Verify uncertain outcome',
        priority_key: 'p1',
        source_kind: 'manual',
        create_default_ticket: true,
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(refreshBoard).toHaveBeenCalledTimes(1)
    expect(controls.createUncertain.value).toBe(false)

    // When both createTask (503) and refreshBoard fail, stay blocked until explicit refresh resolves.
    callOperation.mockRejectedValueOnce(new ApiError('Timeout', 504, {}))
    refreshBoard.mockResolvedValueOnce(false)
    const second = await controls.createTask({
      key: 'manual-task-2',
      title: 'Uncertain task',
      goal: '',
      description: '',
      priority_key: 'p2',
      create_default_ticket: false,
    })
    expect(second).toBe(false)
    expect(controls.createUncertain.value).toBe(true)
    expect(controls.createError.value).toContain('not been repeated')
    // Blocked from repeating createTask while uncertain.
    expect(await controls.createTask({
      key: 'manual-task-2',
      title: 'Uncertain task',
      goal: '',
      description: '',
      priority_key: 'p2',
      create_default_ticket: false,
    })).toBe(false)
    expect(callOperation).toHaveBeenCalledTimes(2)

    refreshBoard.mockResolvedValueOnce(true)
    expect(await controls.refreshUncertainCreate('manual-task-2')).toBe(false)
    expect(controls.createUncertain.value).toBe(false)
    expect(controls.createError.value).toContain('not found')
    wrapper.unmount()
  })

  it('does nothing when disabled (standalone mode gate)', async () => {
    const { wrapper, controls } = setup({ enabled: false })
    await controls.refreshComputers()
    expect(await controls.createTask({
      key: 'blocked',
      title: 'Blocked',
      goal: '',
      description: '',
      priority_key: 'p2',
      create_default_ticket: false,
    })).toBe(false)
    expect(await controls.startDelivery(makeTask(), [])).toBe(false)
    expect(callOperation).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
