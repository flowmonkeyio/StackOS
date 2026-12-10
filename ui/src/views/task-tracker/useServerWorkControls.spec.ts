import { mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TaskDeliveryStateOutStatus } from '@/api'
import { ApiError } from '@/lib/client'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import {
  allowsInlineDeliveryAgents,
  emptyInlineDeliveryAgentsDraft,
  hasRetainedDeliveryAgents,
  resolveWorkflowDeliveryScope,
  useServerWorkControls,
  validateInlineDeliveryAgents,
  type ConnectedComputer,
} from './useServerWorkControls'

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

function makeTicket(overrides: Partial<TrackerTicket> = {}): TrackerTicket {
  return {
    id: 10,
    project_id: 7,
    tracker_id: 1,
    task_id: 1,
    task_key: 'workflow-990',
    parent_ticket_id: null,
    parent_ticket_key: null,
    run_plan_id: 990,
    run_plan_step_id: 100,
    run_id: null,
    agent_request_id: null,
    key: 'workflow-990-deliver',
    title: 'Deliver',
    goal: 'Deliver step',
    status: 'in-progress',
    kind: 'ticket',
    assignee: null,
    priority_key: 'p1',
    lane_key: 'planning',
    order_index: 0,
    blocker_reason: null,
    outcome: null,
    effort: null,
    source_kind: 'workflow',
    source_json: { run_plan_id: 990, run_plan_step_id: 100, step_id: 'deliver' },
    definition_of_done_json: [],
    constraints_json: [],
    expected_changes_json: [],
    allowed_paths_json: [],
    completion_evidence_json: null,
    context_json: null,
    metadata_json: null,
    created_by: null,
    claimed_at: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    started_at: null,
    completed_at: null,
    dependency_keys: [],
    blocked_by: [],
    reference_count: 0,
    link_count: 0,
    ...overrides,
  }
}

function setup(opts: { enabled?: boolean; catalogueMode?: boolean; existingKeys?: string[]; refreshBoardResult?: boolean } = {}) {
  callOperation.mockReset()
  const projectId = ref(7)
  const enabled = ref(opts.enabled ?? true)
  const catalogueMode = ref(opts.catalogueMode ?? false)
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
          catalogueMode: () => catalogueMode.value,
          currentScope: () => inScope.value,
          refreshBoard,
          refreshTaskDetail,
          hasTaskKey: (key) => knownKeys.has(key),
        })
        return () => null
      },
    }),
  )
  return { wrapper, controls, projectId, enabled, catalogueMode, inScope, knownKeys, refreshBoard, refreshTaskDetail }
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

  it('selects the canonical running workflow mirror step on completed-first initial handoff', async () => {
    const { wrapper, controls } = setup()
    const workflowTask = makeTask({
      key: 'workflow-990',
      source_kind: 'workflow',
      source_json: { run_plan_id: 990, template_key: 'engineering.tracked-delivery' },
      status: 'in-progress',
      board_column: 'todo',
    })
    const completedFirst = makeTicket({
      id: 1,
      key: 'workflow-990-plan',
      status: 'complete',
      run_plan_step_id: 101,
      source_json: { run_plan_id: 990, run_plan_step_id: 101, step_id: 'plan' },
    })
    const childTicket = makeTicket({
      id: 2,
      key: 'child-task-01',
      source_kind: 'manual',
      parent_ticket_id: 3,
      parent_ticket_key: 'workflow-990-verify-delivery',
      status: 'in-progress',
      run_plan_step_id: 102,
      source_json: { run_plan_id: 990, run_plan_step_id: 102, step_id: 'child-step' },
    })
    const runningMirror = makeTicket({
      id: 3,
      key: 'workflow-990-verify-delivery',
      status: 'in-progress',
      run_plan_step_id: 102,
      source_json: { run_plan_id: 990, run_plan_step_id: 102, step_id: 'verify-delivery' },
    })
    const futureMirror = makeTicket({
      id: 4,
      key: 'workflow-990-review-delivery',
      status: 'not-started',
      run_plan_step_id: 103,
      source_json: { run_plan_id: 990, run_plan_step_id: 103, step_id: 'review-delivery' },
    })
    controls.syncTask(workflowTask.key)
    callOperation.mockResolvedValueOnce({
      items: [{ project_id: 7, connection_id: CONN_ID, status: 'authorized', connection_state: 'connected', unresolved_tasks: [] }],
    })
    await controls.refreshComputers()
    controls.selectedConnectionId.value = CONN_ID
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Workflow delivery queued.' } })
      .mockResolvedValueOnce({ items: [] })

    expect(await controls.startDelivery(workflowTask, [completedFirst, childTicket, runningMirror, futureMirror])).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'verify-delivery',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    wrapper.unmount()
  })

  it('distinguishes blocked mirrors from running mirrors during initial workflow handoff', async () => {
    const { wrapper, controls } = setup()
    const workflowTask = makeTask({
      key: 'workflow-990',
      source_kind: 'workflow',
      source_json: { run_plan_id: 990, template_key: 'engineering.tracked-delivery' },
      status: 'in-progress',
      board_column: 'todo',
    })
    const authorizedComputer: ConnectedComputer = {
      project_id: 7,
      connection_id: CONN_ID,
      status: 'authorized',
      connection_state: 'connected',
      unresolved_tasks: [],
    }
    const blockedSibling = makeTicket({
      id: 21,
      key: 'workflow-990-discover',
      status: 'in-progress',
      blocker_reason: 'Waiting on credentials',
      run_plan_step_id: 201,
      source_json: { run_plan_id: 990, run_plan_step_id: 201, step_id: 'discover' },
    })
    const runningMirror = makeTicket({
      id: 22,
      key: 'workflow-990-verify-delivery',
      status: 'in-progress',
      blocker_reason: null,
      run_plan_step_id: 202,
      source_json: { run_plan_id: 990, run_plan_step_id: 202, step_id: 'verify-delivery' },
    })
    controls.syncTask(workflowTask.key)
    callOperation.mockResolvedValueOnce({ items: [authorizedComputer] })
    await controls.refreshComputers()
    controls.selectedConnectionId.value = CONN_ID

    // Blocked sibling + running mirror selects the sole running mirror (no false ambiguity).
    expect(resolveWorkflowDeliveryScope(workflowTask, [blockedSibling, runningMirror])).toEqual({
      ok: true,
      run_plan_id: 990,
      step_id: 'verify-delivery',
    })
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Workflow delivery queued.' } })
      .mockResolvedValueOnce({ items: [authorizedComputer] })
    expect(await controls.startDelivery(workflowTask, [blockedSibling, runningMirror])).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'verify-delivery',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    const callsAfterBlockedSibling = callOperation.mock.calls.length

    // Sole blocked mirror (no running mirror) rejects locally without calling tracker.startDelivery.
    expect(resolveWorkflowDeliveryScope(workflowTask, [blockedSibling])).toMatchObject({
      ok: false,
      reason: 'missing',
    })
    expect(await controls.startDelivery(workflowTask, [blockedSibling])).toBe(false)
    expect(controls.deliveryError.value).toContain('blocked workflow step')
    expect(callOperation).toHaveBeenCalledTimes(callsAfterBlockedSibling)

    // Preserved whitespace-only blocker_reason ('   ') from RunPlanRecordStepInput still counts as blocked.
    const whitespaceBlocked = makeTicket({
      id: 23,
      key: 'workflow-990-whitespace-blocked',
      status: 'in-progress',
      blocker_reason: '   ',
      run_plan_step_id: 203,
      source_json: { run_plan_id: 990, run_plan_step_id: 203, step_id: 'whitespace-blocked' },
    })
    expect(resolveWorkflowDeliveryScope(workflowTask, [whitespaceBlocked])).toMatchObject({
      ok: false,
      reason: 'missing',
    })
    expect(await controls.startDelivery(workflowTask, [whitespaceBlocked])).toBe(false)
    expect(controls.deliveryError.value).toContain('blocked workflow step')
    expect(callOperation).toHaveBeenCalledTimes(callsAfterBlockedSibling)

    // Whitespace-blocked sibling beside a genuinely running mirror does not cause false ambiguity.
    expect(resolveWorkflowDeliveryScope(workflowTask, [whitespaceBlocked, runningMirror])).toEqual({
      ok: true,
      run_plan_id: 990,
      step_id: 'verify-delivery',
    })
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Workflow delivery queued.' } })
      .mockResolvedValueOnce({ items: [authorizedComputer] })
    expect(await controls.startDelivery(workflowTask, [whitespaceBlocked, runningMirror])).toBe(true)
    expect(callOperation).toHaveBeenLastCalledWith('localRuntime.list', { project_id: 7 })
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'verify-delivery',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    wrapper.unmount()
  })

  it('preserves eligible running retained scope, advances past completed retained scope only to a sole running step, and rejects ineligible scope locally', async () => {
    const { wrapper, controls } = setup()
    const baseWorkflow = makeTask({
      key: 'workflow-990',
      source_kind: 'workflow',
      source_json: { run_plan_id: 990 },
      status: 'in-progress',
      board_column: 'stopped',
    })
    const authorizedComputer: ConnectedComputer = {
      project_id: 7,
      connection_id: CONN_ID,
      status: 'authorized',
      connection_state: 'connected',
      unresolved_tasks: [],
    }
    controls.syncTask(baseWorkflow.key)
    callOperation.mockResolvedValueOnce({ items: [authorizedComputer] })
    await controls.refreshComputers()
    controls.selectedConnectionId.value = CONN_ID

    // 1. Valid retained recovery scope is preserved when its mirror ticket is currently running (unblocked).
    const retainedTask = {
      ...baseWorkflow,
      metadata_json: { delivery: { status: 'stopped', run_plan_id: 990, step_id: 'deliver' } },
    }
    const completedPlan = makeTicket({
      id: 1,
      key: 'workflow-990-plan',
      status: 'complete',
      run_plan_step_id: 101,
      source_json: { step_id: 'plan' },
    })
    const runningDeliver = makeTicket({
      id: 2,
      key: 'workflow-990-deliver',
      status: 'in-progress',
      blocker_reason: null,
      run_plan_step_id: 102,
      source_json: { step_id: 'deliver' },
    })
    const blockedOther = makeTicket({
      id: 3,
      key: 'workflow-990-other',
      status: 'in-progress',
      blocker_reason: 'Blocked sibling',
      run_plan_step_id: 103,
      source_json: { step_id: 'other' },
    })
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Resumed delivery.' } })
      .mockResolvedValueOnce({ items: [authorizedComputer] })
    expect(await controls.startDelivery(retainedTask, [completedPlan, runningDeliver, blockedOther])).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'deliver',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )

    // 2. Completed retained scope (discovery complete) with verify-delivery running NEVER submits discovery;
    // it resolves the sole running unblocked step (verify-delivery) permitted by start_delivery.
    const staleCompletedRetained = {
      ...baseWorkflow,
      metadata_json: { delivery: { status: 'stopped', run_plan_id: 990, step_id: 'discovery' } },
    }
    const completedDiscovery = makeTicket({
      id: 4,
      key: 'workflow-990-discovery',
      status: 'complete',
      run_plan_step_id: 104,
      source_json: { step_id: 'discovery' },
    })
    const runningVerify = makeTicket({
      id: 5,
      key: 'workflow-990-verify-delivery',
      status: 'in-progress',
      blocker_reason: null,
      run_plan_step_id: 105,
      source_json: { step_id: 'verify-delivery' },
    })
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Started verify-delivery.' } })
      .mockResolvedValueOnce({ items: [authorizedComputer] })
    expect(
      await controls.startDelivery(staleCompletedRetained, [completedDiscovery, blockedOther, runningVerify]),
    ).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'verify-delivery',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(
      callOperation.mock.calls.some(
        ([name, args]) => name === 'tracker.startDelivery' && (args as { step_id?: string })?.step_id === 'discovery',
      ),
    ).toBe(false)
    const callsAfterValidStarts = callOperation.mock.calls.length

    // 3. Completed retained scope with no running step (or multiple running steps) rejects locally.
    expect(
      resolveWorkflowDeliveryScope(staleCompletedRetained, [completedDiscovery, blockedOther]),
    ).toMatchObject({ ok: false, reason: 'missing' })
    expect(await controls.startDelivery(staleCompletedRetained, [completedDiscovery, blockedOther])).toBe(false)
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)

    const runningA = makeTicket({ id: 11, key: 'workflow-990-step-a', status: 'in-progress', blocker_reason: null, run_plan_step_id: 201, source_json: { step_id: 'step-a' } })
    const runningB = makeTicket({ id: 12, key: 'workflow-990-step-b', status: 'in-progress', blocker_reason: null, run_plan_step_id: 202, source_json: { step_id: 'step-b' } })
    expect(
      resolveWorkflowDeliveryScope(staleCompletedRetained, [completedDiscovery, runningA, runningB]),
    ).toMatchObject({ ok: false, reason: 'ambiguous' })
    expect(await controls.startDelivery(staleCompletedRetained, [completedDiscovery, runningA, runningB])).toBe(false)
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)

    // 4. Ineligible retained scope (missing mirror, blocked retained mirror, failed retained mirror, or active delivery)
    // rejects locally without submitting the stale step or guessing another step.
    expect(resolveWorkflowDeliveryScope(retainedTask, [completedPlan])).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(retainedTask, [completedPlan])).toBe(false)

    const blockedRetainedMirror = makeTicket({
      id: 13,
      key: 'workflow-990-deliver',
      status: 'in-progress',
      blocker_reason: 'Blocked on fixture',
      run_plan_step_id: 102,
      source_json: { step_id: 'deliver' },
    })
    expect(resolveWorkflowDeliveryScope(retainedTask, [blockedRetainedMirror, runningVerify])).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(retainedTask, [blockedRetainedMirror, runningVerify])).toBe(false)
    expect(controls.deliveryError.value).toContain('blocked')

    const whitespaceBlockedRetainedMirror = makeTicket({
      id: 16,
      key: 'workflow-990-deliver',
      status: 'in-progress',
      blocker_reason: '   ',
      run_plan_step_id: 102,
      source_json: { step_id: 'deliver' },
    })
    expect(
      resolveWorkflowDeliveryScope(retainedTask, [whitespaceBlockedRetainedMirror, runningVerify]),
    ).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(retainedTask, [whitespaceBlockedRetainedMirror, runningVerify])).toBe(false)
    expect(controls.deliveryError.value).toContain('blocked')

    const failedRetainedMirror = makeTicket({
      id: 14,
      key: 'workflow-990-deliver',
      status: 'failed',
      run_plan_step_id: 102,
      source_json: { step_id: 'deliver' },
    })
    expect(resolveWorkflowDeliveryScope(retainedTask, [failedRetainedMirror, runningVerify])).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(retainedTask, [failedRetainedMirror, runningVerify])).toBe(false)

    const activeDeliveryTask = {
      ...baseWorkflow,
      metadata_json: { delivery: { status: 'running', run_plan_id: 990, step_id: 'discovery' } },
    }
    expect(resolveWorkflowDeliveryScope(activeDeliveryTask, [completedDiscovery, runningVerify])).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(activeDeliveryTask, [completedDiscovery, runningVerify])).toBe(false)
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)

    // 5. Missing running mirror step (only completed/not-started mirrors or child tickets) rejects locally without calling tracker.startDelivery.
    const childOnly = [
      makeTicket({
        id: 15,
        key: 'child-only',
        source_kind: 'manual',
        parent_ticket_id: 99,
        parent_ticket_key: 'workflow-990-deliver',
        status: 'in-progress',
        run_plan_step_id: 102,
        source_json: { step_id: 'deliver' },
      }),
    ]
    expect(resolveWorkflowDeliveryScope(baseWorkflow, [completedPlan, ...childOnly])).toMatchObject({
      ok: false,
      reason: 'missing',
    })
    expect(await controls.startDelivery(baseWorkflow, [completedPlan, ...childOnly])).toBe(false)
    expect(controls.deliveryError.value).toContain('running (in-progress) workflow step')
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)

    // 6. Ambiguous running mirror steps reject locally without calling tracker.startDelivery.
    expect(resolveWorkflowDeliveryScope(baseWorkflow, [runningA, runningB])).toMatchObject({
      ok: false,
      reason: 'ambiguous',
    })
    expect(await controls.startDelivery(baseWorkflow, [runningA, runningB])).toBe(false)
    expect(controls.deliveryError.value).toContain('ambiguous')
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)

    // 7. Incomplete or mismatched retained delivery scope rejects locally without guessing another step.
    const mismatchedRetained = {
      ...baseWorkflow,
      metadata_json: { delivery: { status: 'stopped', run_plan_id: 991, step_id: 'deliver' } },
    }
    expect(resolveWorkflowDeliveryScope(mismatchedRetained, [runningA])).toMatchObject({
      ok: false,
      reason: 'invalid_retained',
    })
    expect(await controls.startDelivery(mismatchedRetained, [runningA])).toBe(false)
    expect(controls.deliveryError.value).toContain('incomplete or mismatched')
    expect(callOperation).toHaveBeenCalledTimes(callsAfterValidStarts)
    wrapper.unmount()
  })

  it('validates and sends optional inline Codex agents only for fresh ordinary tasks in catalogueMode', async () => {
    const freshTask = makeTask({ key: 'fresh-ordinary', metadata_json: null })
    const emptyStubTask = makeTask({ key: 'empty-stub', metadata_json: { delivery: { agents: {} } } })
    const workflowTask = makeTask({
      key: 'workflow-990',
      source_kind: 'workflow',
      source_json: { run_plan_id: 990 },
      status: 'in-progress',
    })
    const retainedAgentsTask = makeTask({
      key: 'retained-agents',
      metadata_json: {
        delivery: {
          status: 'stopped',
          agents: {
            delivery_agent: { name: 'saved-builder', instructions: 'Build', host_key: 'codex' },
            review_agent: { name: 'saved-reviewer', instructions: 'Review', host_key: 'codex' },
          },
        },
      },
    })
    const legacyRetainedTask = makeTask({
      key: 'legacy-retained',
      metadata_json: {
        delivery: {
          delivery_agent: { name: 'legacy-builder', instructions: 'Build' },
        },
      },
    })
    const resumedTask = makeTask({
      key: 'resumed-task',
      status: 'in-progress',
      board_column: 'stopped',
      delivery: {
        status: TaskDeliveryStateOutStatus.stopped,
        ticketKey: null,
        reason: 'Stopped',
        stop_context: null,
        needs_attention: false,
        stop_unconfirmed: false,
      },
    })

    // Helper checks mirror backend retention semantics.
    expect(hasRetainedDeliveryAgents(freshTask)).toBe(false)
    expect(hasRetainedDeliveryAgents(emptyStubTask)).toBe(false)
    expect(hasRetainedDeliveryAgents(retainedAgentsTask)).toBe(true)
    expect(hasRetainedDeliveryAgents(legacyRetainedTask)).toBe(true)
    expect(hasRetainedDeliveryAgents(resumedTask)).toBe(true)
    expect(allowsInlineDeliveryAgents(freshTask, true)).toBe(true)
    expect(allowsInlineDeliveryAgents(freshTask, false)).toBe(false)
    expect(allowsInlineDeliveryAgents(workflowTask, true)).toBe(false)
    expect(allowsInlineDeliveryAgents(retainedAgentsTask, true)).toBe(false)
    expect(allowsInlineDeliveryAgents(legacyRetainedTask, true)).toBe(false)
    expect(allowsInlineDeliveryAgents(resumedTask, true)).toBe(false)

    // Validation semantics.
    expect(validateInlineDeliveryAgents(emptyInlineDeliveryAgentsDraft())).toEqual({
      state: 'empty',
      valid: true,
      error: null,
      payload: null,
    })
    expect(
      validateInlineDeliveryAgents({
        deliveryName: '   ',
        deliveryInstructions: '',
        reviewName: '',
        reviewInstructions: '',
      }).valid,
    ).toBe(false)
    expect(
      validateInlineDeliveryAgents({
        deliveryName: '  same-codex ',
        deliveryInstructions: 'Build',
        reviewName: 'same-codex',
        reviewInstructions: 'Review',
      }),
    ).toMatchObject({ state: 'invalid', valid: false })
    expect(
      validateInlineDeliveryAgents({
        deliveryName: '  codex-builder ',
        deliveryInstructions: '  Deliver changes  ',
        reviewName: ' codex-reviewer ',
        reviewInstructions: '  Review independently  ',
      }),
    ).toEqual({
      state: 'valid',
      valid: true,
      error: null,
      payload: {
        delivery_agent: {
          name: 'codex-builder',
          instructions: 'Deliver changes',
          host_key: 'codex',
        },
        review_agent: {
          name: 'codex-reviewer',
          instructions: 'Review independently',
          host_key: 'codex',
        },
      },
    })

    const { wrapper, controls, catalogueMode } = setup({ catalogueMode: true })
    const computer: ConnectedComputer = {
      project_id: 7,
      connection_id: CONN_ID,
      status: 'authorized',
      connection_state: 'connected',
      unresolved_tasks: [],
    }
    const validDraft = {
      deliveryName: '  codex-builder ',
      deliveryInstructions: '  Implement ticket  ',
      reviewName: ' codex-reviewer ',
      reviewInstructions: '  Verify independently  ',
    }

    controls.syncTask(freshTask.key)
    callOperation.mockResolvedValueOnce({ items: [computer] })
    await controls.refreshComputers()
    controls.selectedConnectionId.value = CONN_ID

    // 1. Blank draft omits delivery_agent/review_agent (1-click defaults path).
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Queued.' } })
      .mockResolvedValueOnce({ items: [computer] })
    expect(await controls.startDelivery(freshTask, [], emptyInlineDeliveryAgentsDraft())).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      { project_id: 7, task_key: 'fresh-ordinary', connection_id: CONN_ID },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )

    // 2. Partial or duplicate inline agents reject locally with zero tracker.startDelivery calls.
    const callsBeforeInvalid = callOperation.mock.calls.length
    expect(
      await controls.startDelivery(freshTask, [], {
        deliveryName: 'codex-builder',
        deliveryInstructions: '',
        reviewName: 'codex-reviewer',
        reviewInstructions: 'Review',
      }),
    ).toBe(false)
    expect(controls.deliveryError.value).toContain('both delivery and review')
    expect(
      await controls.startDelivery(freshTask, [], {
        deliveryName: 'same',
        deliveryInstructions: 'Build',
        reviewName: ' same ',
        reviewInstructions: 'Review',
      }),
    ).toBe(false)
    expect(controls.deliveryError.value).toContain('distinct')
    expect(callOperation).toHaveBeenCalledTimes(callsBeforeInvalid)

    // 3. Valid inline agents emit ONLY { name, instructions, host_key: 'codex' } (never source_ref/project_dir/mcp_config_ref).
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Queued inline.' } })
      .mockResolvedValueOnce({ items: [computer] })
    expect(await controls.startDelivery(freshTask, [], validDraft)).toBe(true)
    const inlineCall = callOperation.mock.calls.find(
      ([name, args]) => name === 'tracker.startDelivery' && 'delivery_agent' in (args as Record<string, unknown>),
    )
    expect(inlineCall).toBeDefined()
    const inlineArgs = inlineCall![1] as Record<string, unknown>
    expect(inlineArgs).toEqual({
      project_id: 7,
      task_key: 'fresh-ordinary',
      connection_id: CONN_ID,
      delivery_agent: {
        name: 'codex-builder',
        instructions: 'Implement ticket',
        host_key: 'codex',
      },
      review_agent: {
        name: 'codex-reviewer',
        instructions: 'Verify independently',
        host_key: 'codex',
      },
    })
    expect(inlineArgs).not.toHaveProperty('project_dir')
    expect(inlineArgs).not.toHaveProperty('mcp_config_ref')
    expect(inlineArgs.delivery_agent).not.toHaveProperty('source_ref')
    expect(inlineArgs.review_agent).not.toHaveProperty('source_ref')

    // 4. Retained agents, legacy retained agents, and resumed tasks NEVER send delivery_agent/review_agent.
    for (const blockedTask of [retainedAgentsTask, legacyRetainedTask, resumedTask]) {
      controls.syncTask(blockedTask.key)
      controls.selectedConnectionId.value = CONN_ID
      callOperation
        .mockResolvedValueOnce({ data: { status: 'queued', message: 'Resumed.' } })
        .mockResolvedValueOnce({ items: [computer] })
      expect(await controls.startDelivery(blockedTask, [], validDraft)).toBe(true)
      expect(callOperation).toHaveBeenCalledWith(
        'tracker.startDelivery',
        { project_id: 7, task_key: blockedTask.key, connection_id: CONN_ID },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      )
    }

    // 5. Workflow tasks NEVER send delivery_agent/review_agent.
    const runningMirror = makeTicket({
      id: 50,
      key: 'workflow-990-deliver',
      task_key: 'workflow-990',
      status: 'in-progress',
      blocker_reason: null,
      run_plan_step_id: 500,
      source_json: { run_plan_id: 990, run_plan_step_id: 500, step_id: 'deliver' },
    })
    controls.syncTask(workflowTask.key)
    controls.selectedConnectionId.value = CONN_ID
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Workflow started.' } })
      .mockResolvedValueOnce({ items: [computer] })
    expect(await controls.startDelivery(workflowTask, [runningMirror], validDraft)).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'workflow-990',
        connection_id: CONN_ID,
        run_plan_id: 990,
        step_id: 'deliver',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )

    // 6. Outside catalogueMode, inline agents are never attached even on fresh ordinary tasks.
    catalogueMode.value = false
    controls.syncTask(freshTask.key)
    controls.selectedConnectionId.value = CONN_ID
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Non-catalogue started.' } })
      .mockResolvedValueOnce({ items: [computer] })
    const callsBeforeNonCatalogue = callOperation.mock.calls.length
    expect(await controls.startDelivery(freshTask, [], validDraft)).toBe(true)
    expect(callOperation.mock.calls[callsBeforeNonCatalogue]).toEqual([
      'tracker.startDelivery',
      { project_id: 7, task_key: 'fresh-ordinary', connection_id: CONN_ID },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    ])
    wrapper.unmount()
  })

  it('supports inline Codex agents via serverMode (browser server UI) and stops ordinary connected delivery via tracker.rejectTask', async () => {
    callOperation.mockReset()
    const projectId = ref(7)
    const refreshBoard = vi.fn(async () => true)
    const refreshTaskDetail = vi.fn(async () => {})
    let controls!: ReturnType<typeof useServerWorkControls>
    const wrapper = mount(
      defineComponent({
        setup() {
          controls = useServerWorkControls({
            projectId,
            enabled: () => true,
            serverMode: () => true,
            catalogueMode: () => false,
            currentScope: () => true,
            refreshBoard,
            refreshTaskDetail,
            hasTaskKey: () => true,
          })
          return () => null
        },
      }),
    )

    const computer: ConnectedComputer = {
      project_id: 7,
      connection_id: CONN_ID,
      status: 'authorized',
      connection_state: 'connected',
      unresolved_tasks: [],
    }
    callOperation.mockResolvedValueOnce({ items: [computer] })
    await controls.refreshComputers()

    const freshTask = makeTask({ key: 'browser-manual-1', metadata_json: null })
    controls.syncTask(freshTask.key)
    controls.selectedConnectionId.value = CONN_ID
    callOperation
      .mockResolvedValueOnce({ data: { status: 'queued', message: 'Started.' } })
      .mockResolvedValueOnce({ items: [computer] })
    expect(
      await controls.startDelivery(freshTask, [], {
        deliveryName: 'builder',
        deliveryInstructions: 'Ship it',
        reviewName: 'reviewer',
        reviewInstructions: 'Verify it',
      }),
    ).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.startDelivery',
      {
        project_id: 7,
        task_key: 'browser-manual-1',
        connection_id: CONN_ID,
        delivery_agent: { name: 'builder', instructions: 'Ship it', host_key: 'codex' },
        review_agent: { name: 'reviewer', instructions: 'Verify it', host_key: 'codex' },
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )

    // Workflow tasks cannot be stopped via stopDelivery (they use runPlan.abort).
    const workflowTask = makeTask({
      key: 'workflow-55',
      source_kind: 'workflow',
      source_json: { run_plan_id: 55 },
    })
    controls.syncTask(workflowTask.key)
    expect(await controls.stopDelivery(workflowTask)).toBe(false)
    expect(controls.stopError.value).toContain('run plan')

    // Ordinary task calls tracker.rejectTask without actor and refreshes on success.
    controls.syncTask(freshTask.key)
    callOperation
      .mockResolvedValueOnce({ data: { task: { key: freshTask.key, status: 'aborted' } } })
      .mockResolvedValueOnce({ items: [computer] })
    expect(await controls.stopDelivery(freshTask)).toBe(true)
    expect(callOperation).toHaveBeenCalledWith(
      'tracker.rejectTask',
      {
        project_id: 7,
        task_key: 'browser-manual-1',
        reason: 'Aborted by operator.',
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(controls.stopNotice.value).toContain('stopped')

    // 409 stop-unconfirmed refreshes board, detail, and computers and surfaces the detail.
    refreshBoard.mockClear()
    refreshTaskDetail.mockClear()
    callOperation
      .mockRejectedValueOnce(new ApiError('Managed process termination could not be confirmed.', 409, null))
      .mockResolvedValueOnce({ items: [computer] })
    expect(await controls.stopDelivery(freshTask)).toBe(false)
    expect(controls.stopError.value).toContain('could not be confirmed')
    expect(refreshBoard).toHaveBeenCalledTimes(1)
    expect(refreshTaskDetail).toHaveBeenCalledWith('browser-manual-1')
    wrapper.unmount()
  })
})
