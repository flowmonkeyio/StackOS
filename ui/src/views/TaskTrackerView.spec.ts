import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, createWebHistory } from 'vue-router'
import { TaskDeliveryStateOutAllowed_actions as Action, TaskDeliveryStateOutStatus } from '@/api'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { agentStatsFixture } from './home/agentStatsFixtures'
import TaskTrackerView from './TaskTrackerView.vue'
import { ApiError } from '@/lib/client'
import { withDialogHistory } from '@/lib/dialogHistory'
import { defaultBoardFilters, saveBoardFilters } from './task-tracker/boardFilters'
import dagre from '@dagrejs/dagre'
import { defineComponent, inject } from 'vue'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { useRunAbort } from '@/composables/useRunAbort'

const FeedProbe = defineComponent({ setup() { return { feed: inject(usageFeedKey) } }, template: '<span data-feed>{{ feed?.status }}</span>' })

const mocks = vi.hoisted(() => ({ callOperation: vi.fn(), close: vi.fn(), stream: vi.fn() }))
vi.mock('@/lib/operations', () => ({ callOperation: mocks.callOperation }))
vi.mock('@/lib/task-tracker/liveEvents', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/task-tracker/liveEvents')>(), openTrackerStatusStream: mocks.stream,
}))

const taskA = trackerTask({ title: 'Alpha task' })
const taskB = trackerTask({ id: 2, key: 'task-b', title: 'Beta task', status: 'complete', completed_at: '2026-11-09T12:00:00Z' })
const ticketA = trackerTicket()
const ticketB = trackerTicket({ id: 12, key: 'ticket-b', title: 'Beta ticket', task_id: 2, task_key: 'task-b', status: 'complete' })

function dataMock(tasks = [taskA, taskB], tickets = [ticketA, ticketB], graphNodes = false, revision = 1) {
  mocks.callOperation.mockImplementation(async (operation: string, args: Record<string, unknown>) => {
    if (operation === 'tracker.taskActivity' || operation === 'tracker.taskResults') return {
      project_id: args.project_id, task_key: args.task_key, items: [], next_cursor: null, warnings: [], coverage: 'Recorded sources',
    }
    if (operation === 'executionContext.list') return { items: [], total_estimate: 0, next_cursor: null }
    if (operation !== 'tracker.get') throw new Error(`Unexpected operation ${operation}`)
    if (args.task_key) {
      const result = trackerSnapshot(tasks.filter(task => task.key === args.task_key), tickets.filter(ticket => ticket.task_key === args.task_key), args.include_graph === true)
      result.tracker.rev = revision
      if (result.graph && graphNodes) result.graph.nodes = result.tickets.map(ticket => ({
        id: `ticket:${ticket.key}`, type: 'ticket', parent_id: null, label: ticket.title,
        status: ticket.status, lane_key: ticket.lane_key, priority_key: ticket.priority_key, data: {},
      }))
      return projected(scoped(result, Number(args.project_id)), args.projection)
    }
    const index = tasks.map(task => {
      const children = tickets.filter(ticket => ticket.task_key === task.key)
      return { ...task, ticket_summary: {
        total_count: children.length, terminal_count: children.filter(ticket => ticket.status === 'complete').length,
        in_progress_count: children.filter(ticket => ticket.status === 'in-progress').length, blocked_count: 0,
        status_counts: Object.fromEntries(children.map(ticket => [ticket.status, 1])),
        assignees: [], search_text: children.map(ticket => ticket.title).join(' '),
      }}
    })
    const result = trackerSnapshot(index, [])
    result.tracker.rev = revision
    return projected(scoped(result, Number(args.project_id)), args.projection)
  })
}
function projected(snapshot: TrackerSnapshot, projection: unknown): TrackerSnapshot {
  if (projection !== 'ui') return snapshot
  // Match lightweight reads: full content and evidence are absent, not empty.
  const summarize = (item: TrackerTask | TrackerTicket) => Object.fromEntries(Object.entries(item).filter(([key]) => ![
    'definition_of_done_json', 'constraints_json', 'expected_outcomes_json', 'expected_changes_json',
    'allowed_paths_json', 'completion_evidence_json', 'context_json',
  ].includes(key)))
  return { ...snapshot, projection: 'ui', tasks: snapshot.tasks.map(summarize), tickets: snapshot.tickets.map(summarize) } as TrackerSnapshot
}
function scoped(snapshot: TrackerSnapshot, projectId: number): TrackerSnapshot {
  return { ...snapshot, tracker: { ...snapshot.tracker, project_id: projectId },
    tasks: snapshot.tasks.map(task => ({ ...task, project_id: projectId })),
    tickets: snapshot.tickets.map(ticket => ({ ...ticket, project_id: projectId })) }
}

async function render(url = '/projects/7/tasks', realDialogs = false, realControls = false, realBoard = false, realCapacity = false, history = createMemoryHistory()) {
  const router = createRouter({ history: withDialogHistory(history), routes: [
    { path: '/projects/:id/tasks', component: TaskTrackerView },
    { path: '/other', component: { template: '<div>Other page</div>' } },
  ] })
  await router.push(url)
  await router.isReady()
  const wrapper = mount({ template: '<RouterView :key="$route.params.id" />' }, {
    attachTo: realDialogs || realBoard ? document.body : undefined,
    global: { plugins: [router, createPinia()], stubs: {
      ProjectPageHeader: { template: '<header><slot name="actions" /></header>' },
      DeliveryCapacityControl: realCapacity ? false : { name: 'DeliveryCapacityControl', props: ['projectId'], template: '<div data-test="queue-control" />' },
      TaskTrackerCommandPanel: realControls ? false : { name: 'TaskTrackerCommandPanel', props: ['viewMode','activeTaskKey','taskOptions','search','filtersActive','boardFilters','taskAgentStats','taskAutomated','taskDelivery','abortTarget'], template: '<nav />' },
      TrackerBoardPanel: realBoard ? false : { name: 'TrackerBoardPanel', components: { FeedProbe }, props: ['rows','hideEmptyColumns','editPending','editPendingColumns','editError'], template: '<section data-test="board"><FeedProbe /><button v-for="row in rows" :key="row.key" @click="$emit(\'openTask\', row.key)">{{ row.task.title }}</button></section>' },
      TrackerGraphPanel: { name: 'TrackerGraphPanel', components: { FeedProbe }, props: ['loading','activeTaskTitle','selectedTicket','selectionVisible','selectionLabel','selectionStats','flow'], template: '<section data-test="graph"><FeedProbe /></section>' },
      TrackerWarningSummary: true,
      TrackerTaskDetailDialog: realDialogs ? false : { name: 'TrackerTaskDetailDialog', props: ['modelValue','task','tickets','loading','error','contexts','ticket','ticketKey','results','activity','refreshContent'], template: '<aside />' },
      TrackerTicketDetailPanel: realDialogs ? false : { name: 'TrackerTicketDetailPanel', props: ['modelValue','ticket','parentTask','loading','error','presentation'], template: '<aside />' },
    }},
  })
  await flushPromises()
  return { wrapper, router, controls: () => wrapper.findComponent({ name: 'TaskTrackerCommandPanel' }), board: () => wrapper.findComponent({ name: 'TrackerBoardPanel' }), dialog: () => wrapper.findComponent({ name: 'TrackerTaskDetailDialog' }) }
}

const popup = () => new DOMWrapper(document.body)
async function decideDiscard(label: 'Discard changes' | 'Keep editing') {
  await flushPromises()
  const prompt = popup().findAll('[role="dialog"]').at(-1)!
  expect(prompt.get('h2').text()).toContain('Discard')
  await prompt.findAll('button').find(button => button.text() === label)!.trigger('click')
  await flushPromises()
}

describe('Work delivery controls', () => {
  const managed = () => trackerTask({
    status: 'in-progress', board_column: 'in-progress', title: 'Alpha task',
    delivery: { status: TaskDeliveryStateOutStatus.running, handoff_id: 'a'.repeat(32), allowed_actions: [Action.pause, Action.take_over], ticketKey: ticketA.key, reason: null, stop_context: null },
  })
  const button = (label: string) => popup().findAll('[role="dialog"] button').find(item => item.text() === label)!
  async function menu(label: string) {
    await popup().get('[aria-label="Task actions for Alpha task"]').trigger('click')
    await popup().findAll('[role="menuitem"]').find(item => item.text() === label)!.trigger('click')
    await flushPromises()
  }
  it('takes over an ordinary task only on confirmation and refreshes the board', async () => {
    const task = managed()
    dataMock([task])
    const get = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      if (name !== 'tracker.takeOverDelivery') return get(name, args)
      task.delivery = { ...task.delivery!, status: TaskDeliveryStateOutStatus.manual, handoff_id: 'b'.repeat(32), allowed_actions: [Action.resume] }
      return { data: { task_key: task.key, status: 'manual', handoff_id: task.delivery.handoff_id } }
    })
    const { wrapper } = await render(undefined, true, true, true)
    try {
      await menu('Take over')
      expect(popup().get('[role="dialog"]').text()).toContain('Alpha task')
      await button('Cancel').trigger('click')
      await flushPromises()
      await menu('Take over')
      await button('Take over').trigger('click')
      await flushPromises()
      expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.takeOverDelivery')).toEqual([
        ['tracker.takeOverDelivery', expect.objectContaining({
          task_key: task.key, project_id: 7, expected_status: 'running', expected_handoff_id: 'a'.repeat(32),
          reason: expect.any(String), idempotency_key: expect.any(String),
        }), { signal: expect.any(AbortSignal) }],
      ])
      expect(wrapper.get('.tracker-board__state').text()).toBe('Manual control')
      expect(wrapper.find('.tracker-board__automated').exists()).toBe(false)
      expect(wrapper.find('.tracker-board__usage').exists()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('does not reuse manual guidance from the graph after the post-resume index read fails', async () => {
    const task = managed()
    task.delivery = { ...task.delivery!, status: TaskDeliveryStateOutStatus.manual, allowed_actions: [Action.resume] }
    dataMock([task], [ticketA], true)
    const graph = '/projects/7/tasks?view=graph&task=task-a'
    const { wrapper, router } = await render(graph, true, true)
    try {
      const details = graph + '&detail=task-a'
      await router.push(details)
      await flushPromises()
      expect(popup().text()).toContain('Continue in your terminal')
      await popup().get('[role="dialog"] [aria-label="Task actions"]').trigger('click')
      await popup().get('[role="menuitem"]').trigger('click')
      await flushPromises()
      mocks.callOperation
        .mockResolvedValueOnce({ data: { task_key: task.key, status: 'queued', handoff_id: 'b'.repeat(32) } })
        .mockRejectedValueOnce(new Error('Disconnected'))
      await button('Resume delivery').trigger('click')
      await flushPromises()
      expect(popup().text()).toContain('Delivery status unavailable')
      await popup().findAll('[role="dialog"]').at(-1)!.get('footer button').trigger('click')
      await router.push(graph)
      await flushPromises()
      const queued = { ...task, delivery: { ...task.delivery, status: TaskDeliveryStateOutStatus.queued, handoff_id: 'b'.repeat(32), allowed_actions: [Action.pause] } }
      dataMock([queued], [ticketA], true, 2)
      await router.push(details)
      await flushPromises()
      const reopened = popup().get('[role="dialog"]')
      expect(reopened.text()).not.toContain('Continue in your terminal')
      expect(reopened.text()).toContain('Automated')
    } finally { wrapper.unmount() }
  })

  it('shows an unconfirmed delivery change without offering to submit it twice', async () => {
    dataMock([managed()])
    const get = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      if (name === 'tracker.pauseDelivery') throw new DOMException('Timed out', 'TimeoutError')
      return get(name, args)
    })
    const { wrapper } = await render(undefined, true, true, true)
    try {
      await menu('Pause delivery')
      await button('Pause delivery').trigger('click')
      await flushPromises()
      const dialog = popup().get('[role="dialog"]')
      expect(dialog.get('[role="alert"]').text()).toContain('could not be confirmed')
      expect(dialog.get('.ui-dialog__footer').text()).toBe('Close')
      await button('Close').trigger('click')
      await flushPromises()
      expect(popup().find('[role="dialog"]').exists()).toBe(false)
      expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.pauseDelivery')).toHaveLength(1)
    } finally { wrapper.unmount() }
  })
})

describe('Work run abort ownership', () => {
  const running = trackerTask({
    title: 'Alpha task', source_kind: 'workflow', source_json: { run_plan_id: 502 },
    delivery: { status: TaskDeliveryStateOutStatus.running, ticketKey: ticketA.key, reason: null, stop_context: null },
  })
  const aborted = trackerTask({ ...running, status: 'aborted', board_column: 'aborted',
    delivery: { ...running.delivery!, status: TaskDeliveryStateOutStatus.stopped } })
  const conflict = () => new ApiError('Stop unconfirmed', 409, {
    detail: 'Run aborted, but managed process termination could not be confirmed.',
    data: { run_plan_id: 502, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
  })
  const success = { data: { id: 502, project_id: 7, status: 'aborted', cancellation: { status: 'managed_stopped' } } }
  const button = (name: string) => popup().findAll('[role="dialog"] button').find(button => button.text() === name)!
  const calls = () => mocks.callOperation.mock.calls.filter(([operation]) => operation === 'runPlan.abort')
  async function open(origin: string, task = running) {
    mocks.callOperation.mockClear()
    dataMock([task], [ticketA])
    const query = origin === 'graph' ? '?view=graph&task=task-a' : origin === 'detail' ? '?detail=task-a' : ''
    const app = await render('/projects/7/tasks' + query, true, true, true)
    const trigger = origin === 'detail' ? popup().get('.ui-dialog__footer [aria-label^="Run actions for"]')
      : app.wrapper.get(origin === 'graph' ? '[aria-label^="Run actions for Alpha"]' : '[aria-label^="Task actions for Alpha"]')
    await trigger.trigger('click')
    await popup().findAll('[role="menuitem"]').find(item => item.text() === 'Abort run')!.trigger('click')
    await flushPromises()
    return app
  }
  async function update() {
    mocks.stream.mock.calls.at(-1)![0].onEvent({ id: 9988, event_type: 'tracker.task.updated', metadata_json: { task_key: running.key } })
    await flushPromises()
  }
  afterEach(() => { window.localStorage.removeItem('stackos:work-board-filters:7') })

  const failed = trackerTask({ ...aborted, status: 'failed', board_column: 'failed' })
  it('confirms a failed workflow from its graph and refreshes the aborted run', async () => {
    const { wrapper } = await open('graph', failed)
    try {
      expect(popup().text()).toContain('Failure details are kept')
      expect(calls()).toHaveLength(0)
      dataMock([aborted], [ticketA], true, 2)
      mocks.callOperation.mockResolvedValueOnce({ data: { ...success.data, cancellation: { status: 'state_only' } } })
      await button('Abort run').trigger('click')
      await flushPromises()
      expect(calls()).toEqual([['runPlan.abort', expect.objectContaining({ project_id: 7, run_plan_id: 502 })]])
      expect(popup().text()).toContain('No managed invocation was stopped')
    } finally { wrapper.unmount() }
  })

  it('retires a failed workflow confirmation if work resumes', async () => {
    const { wrapper } = await open('graph', failed)
    try {
      dataMock([running], [ticketA], true, 2)
      await update()
      expect(useRunAbort().open.value).toBe(false)
      expect(calls()).toHaveLength(0)
    } finally { wrapper.unmount() }
  })

  it.each(['board', 'graph', 'detail'])('retains the accepted result from %s and re-reads its projection', async origin => {
    const { wrapper, dialog } = await open(origin)
    try {
      dataMock([aborted], [ticketA], true, 2)
      mocks.callOperation.mockClear().mockResolvedValueOnce(success)
      await button('Abort run').trigger('click')
      await flushPromises()
      expect(calls()).toHaveLength(1)
      expect(popup().text()).toContain('automated work stopped')
      const receipt = popup().findAll('[role="dialog"]').find(item => item.text().includes('automated work stopped'))!
      expect(receipt.findAll('footer button').map(item => item.text())).toEqual(['Done'])
      expect(receipt.text()).not.toContain('Stops only')
      expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_index_only: true }), expect.anything())
      if (origin === 'detail') {
        expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: running.key, include_graph: false }), { signal: expect.any(AbortSignal) })
        expect(dialog().props('task').status).toBe('aborted')
      }
      await button('Done').trigger('click')
      await flushPromises()
      expect(useRunAbort().open.value).toBe(false)
      expect(document.activeElement).not.toBe(document.body)
      if (origin === 'detail') expect(popup().get('[role="dialog"]').element.contains(document.activeElement)).toBe(true)
      if (origin === 'board') expect(document.activeElement).toBe(wrapper.get('[aria-label="Task board"]').element)
      if (origin === 'graph') expect(document.activeElement).toBe(wrapper.get('[aria-label="Selected task"]').element)
    } finally { wrapper.unmount() }
  })

  it.each(['board', 'board-visible', 'graph', 'detail'])('keeps %s pending through an earlier status event and lets only this run retry', async origin => {
    if (origin === 'board-visible') saveBoardFilters(7, { ...defaultBoardFilters(), clauses: [] })
    const { wrapper, router } = await open(origin)
    try {
      let reject!: (error: Error) => void
      mocks.callOperation.mockReturnValueOnce(new Promise((_, fail) => { reject = fail }))
      await button('Abort run').trigger('click')
      dataMock([aborted], [ticketA], true, 2)
      await update()
      const retained = popup().text().includes('Aborting…')
      router.back()
      await flushPromises()
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await useRunAbort().abort()
      const beforeReply = mocks.callOperation.mock.calls.length
      reject(conflict())
      await flushPromises()
      expect(retained).toBe(true)
      expect(calls()).toHaveLength(1)
      expect(popup().text()).toContain('Stop not confirmed')
      const reads = mocks.callOperation.mock.calls.slice(beforeReply).filter(([operation]) => operation === 'tracker.get')
      expect(reads.some(([, args]) => args.task_index_only)).toBe(true)
      if (origin === 'detail') expect(reads.some(([, args]) => args.task_key === running.key)).toBe(true)
      if (origin.startsWith('board')) expect(wrapper.find('[aria-label="Aborted"] .tracker-board__card').exists()).toBe(origin === 'board-visible')
      const read = mocks.callOperation.getMockImplementation()!
      mocks.callOperation.mockImplementation((name, ...args) => name === 'runPlan.abort' ? success : read(name, ...args))
      await button('Retry abort').trigger('click')
      await flushPromises()
      expect(calls().map(([, args]) => [args.project_id, args.run_plan_id])).toEqual([[7, 502], [7, 502]])
      expect(popup().text()).toContain('automated work stopped')
    } finally { wrapper.unmount() }
  })

  it.each(['board', 'graph', 'detail'])('retires the %s stop retry after the same task reopens', async origin => {
    const { wrapper } = await open(origin)
    try {
      dataMock([aborted], [ticketA], true, 2)
      mocks.callOperation.mockRejectedValueOnce(conflict())
      await button('Abort run').trigger('click')
      await flushPromises()
      expect(button('Retry abort')).toBeTruthy()
      dataMock([running], [ticketA], true, 3)
      await update()
      await button('Retry abort')?.trigger('click')
      expect(calls()).toHaveLength(1)
      expect(useRunAbort().selected.value).toBeNull()
    } finally { wrapper.unmount() }
  })

  it.each(['board', 'graph', 'detail'])('checks the latest %s state before retrying an unconfirmed stop', async origin => {
    const { wrapper } = await open(origin)
    try {
      dataMock([aborted], [ticketA], true, 2)
      mocks.callOperation.mockRejectedValueOnce(conflict())
      await button('Abort run').trigger('click')
      await flushPromises()
      const before = mocks.callOperation.mock.calls.length
      dataMock([running], [ticketA], true, 3)
      await button('Retry abort').trigger('click')
      await flushPromises()
      expect(mocks.callOperation.mock.calls[before]).toMatchObject(['tracker.get', { task_index_only: true }, expect.anything()])
      expect(calls()).toHaveLength(1)
      expect(useRunAbort().open.value).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('waits for a queued tracker update before a held retry can write', async () => {
    const { wrapper } = await open('board')
    try {
      dataMock([aborted], [ticketA], true, 2)
      mocks.callOperation.mockRejectedValueOnce(conflict())
      await button('Abort run').trigger('click')
      await flushPromises()
      const previous = mocks.callOperation.getMockImplementation()!
      dataMock([running], [ticketA], true, 3)
      const latest = mocks.callOperation.getMockImplementation()!
      let finishCheck!: () => void
      let finishUpdate!: () => void
      const check = new Promise<void>(resolve => { finishCheck = resolve })
      const changed = new Promise<void>(resolve => { finishUpdate = resolve })
      let reads = 0
      mocks.callOperation.mockImplementation(async (name, args, ...rest) => {
        if (name === 'tracker.get' && args.task_index_only) {
          if (++reads === 1) { await check; return previous(name, args, ...rest) }
          await changed
        }
        return latest(name, args, ...rest)
      })
      await button('Retry abort').trigger('click')
      await update()
      finishCheck()
      await flushPromises()
      const pending = useRunAbort().pending.value
      finishUpdate()
      await flushPromises()
      expect(pending).toBe(true)
      expect(reads).toBe(2)
      expect(calls()).toHaveLength(1)
      expect(useRunAbort().open.value).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each(['removed', 'failed', 'replaced', 'denied'])('retires a pending Work run that is %s before a late stop conflict', async boundary => {
    const { wrapper } = await open('board')
    try {
      let reject!: (error: Error) => void
      mocks.callOperation.mockReturnValueOnce(new Promise((_, fail) => { reject = fail }))
      await button('Abort run').trigger('click')
      if (boundary === 'denied') mocks.callOperation.mockRejectedValueOnce(new ApiError('Revoked', 403, {}))
      else dataMock(boundary === 'removed' ? [] : [boundary === 'failed'
        ? { ...running, status: 'failed', board_column: 'failed' }
        : { ...running, source_json: { run_plan_id: 503 } }], [], false, 2)
      await update()
      const retired = !useRunAbort().open.value
      reject(conflict())
      await flushPromises()
      expect(retired).toBe(true)
      expect(useRunAbort().selected.value).toBeNull()
      expect(popup().text()).not.toContain('Retry abort')
      expect(calls()).toHaveLength(1)
    } finally { wrapper.unmount() }
  })
})

describe('Work board navigation', () => {
  it('consumes Back at the Abort prompt and retires it if the underlying task becomes inaccessible', async () => {
    dataMock([{ ...taskA, source_kind: 'workflow', source_json: { run_plan_id: 502 } }], [ticketA])
    const { wrapper, board, router } = await render('/projects/7/tasks', true)
    const prompt = async () => {
      await popup().get('.ui-dialog__footer [aria-label^="Run actions for"]').trigger('click')
      await popup().get('[role="menu"]').trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(popup().findAll('[role="dialog"]')).toHaveLength(2)
    }
    try {
      board().vm.$emit('openTask', taskA.key)
      await flushPromises()
      await prompt()
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.query.detail).toBe(taskA.key)
      expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
      await prompt()
      mocks.callOperation.mockRejectedValueOnce(new ApiError('Access revoked', 403, {}))
      await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
      await flushPromises()
      expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
      expect(popup().text()).not.toContain('Abort run?')
      expect(popup().text()).not.toContain(taskA.title)
      expect(mocks.callOperation.mock.calls.some(([name]) => name === 'runPlan.abort')).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('keeps the task URL and draft through a second browser Back, then honors explicit discard', async () => {
    dataMock([taskA], [ticketA])
    const { wrapper, board, router } = await render('/projects/7/tasks', true, false, false, false, createWebHistory())
    const dialogs = () => popup().findAll('[role="dialog"]')
    try {
      board().vm.$emit('openTask', taskA.key)
      await flushPromises()
      await popup().get('textarea').setValue('Keep this')
      router.back()
      await vi.waitFor(() => expect(dialogs()).toHaveLength(2))
      await vi.waitFor(() => expect(window.location.search).toBe('?detail=task-a'))
      router.back()
      await vi.waitFor(() => expect(dialogs()).toHaveLength(1))
      await vi.waitFor(() => expect(window.location.search).toBe('?detail=task-a'))
      expect(popup().get<HTMLTextAreaElement>('textarea').element.value).toBe('Keep this')
      router.back()
      await vi.waitFor(() => expect(dialogs()).toHaveLength(2))
      await decideDiscard('Discard changes')
      await vi.waitFor(() => expect(dialogs()).toHaveLength(0))
      expect(router.currentRoute.value.query).toEqual({})
      expect(window.location.search).toBe('')
    } finally {
      wrapper.unmount()
      router.options.history.destroy()
      window.history.replaceState(null, '', '/')
    }
  })

  it.each(['', '?view=graph&task=task-a'])('exits a nested ticket to its graph without reviving a dismissed task from %s', async origin => {
    dataMock([taskA], [ticketA])
    const { wrapper, board, router, controls } = await render('/projects/7/tasks' + origin, true)
    try {
      if (origin) controls().vm.$emit('openTaskDetail')
      else board().vm.$emit('openTask', taskA.key)
      await flushPromises()
      await popup().get('[aria-label="Task tickets"] button').trigger('click')
      await flushPromises()
      await popup().findAll('button').find(button => button.text() === 'View graph')!.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ view: 'graph', task: taskA.key })
      if (!origin) {
        router.back()
        await flushPromises()
        expect(router.currentRoute.value.query).toEqual({})
      }
      expect(popup().find('[role="dialog"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('distinguishes a failed first graph read from an empty task and retries the exact selection', async () => {
    dataMock([taskA], [ticketA])
    const original = mocks.callOperation.getMockImplementation()!
    let unavailable = true
    mocks.callOperation.mockImplementation((name, args) => args.include_graph && unavailable
      ? Promise.reject(new Error('Graph unavailable')) : original(name, args))
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a')
    try {
      expect(wrapper.text()).toContain('Graph unavailable')
      expect(wrapper.find('[data-test="graph"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('last read')
      unavailable = false
      await wrapper.findAll('button').find(button => button.text().includes('Retry'))!.trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="graph"]').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('Graph unavailable')
    } finally { wrapper.unmount() }
  })

  it('keeps the owner and dependent ticket names readable and returns to the original graph selection', async () => {
    const second = trackerTicket({ id: 14, key: 'ticket-next', title: 'Next item', dependency_keys: [ticketA.key] })
    dataMock([taskA], [ticketA, second])
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a', true)
    try {
      const graph = wrapper.findComponent({ name: 'TrackerGraphPanel' })
      graph.vm.$emit('nodeClick', { event: new MouseEvent('click'), node: { id: 'ticket:ticket-a', data: { itemKind: 'ticket', itemKey: ticketA.key } } })
      graph.vm.$emit('openSelectedDetail')
      await flushPromises()
      const drawer = () => popup().get('[role="dialog"]')
      expect(drawer().text()).toContain(taskA.title)
      const linked = drawer().findAll('button').find(button => button.text() === second.title)!
      const body = drawer().get<HTMLElement>('.ui-sidepanel__body').element
      body.scrollTop = 440
      await linked.trigger('click')
      await flushPromises()
      expect(body.scrollTop).toBe(0)
      expect(drawer().text()).toContain('Ticket 2 of 2')
      expect(drawer().text()).toContain('Dependency keys')
      expect(drawer().findAll('button').some(button => button.text() === ticketA.title)).toBe(true)
      expect(graph.props('selectedTicket')?.key).toBe(ticketA.key)
      await drawer().get('[aria-label="Previous ticket"]').trigger('click')
      expect(drawer().text()).toContain('Ticket 1 of 2')
      await drawer().findAll('button').find(button => button.text() === 'Close')!.trigger('click')
      await flushPromises()
      expect(graph.props('selectedTicket')?.key).toBe(ticketA.key)
    } finally { wrapper.unmount() }
  })
  it('returns to the Board after stepping through a task without trailing dismissed visits', async () => {
    const second = trackerTicket({ id: 14, key: 'ticket-next', title: 'Next item' })
    dataMock([taskA], [ticketA, second])
    const { wrapper, router, board } = await render('/projects/7/tasks', true)
    try {
      board().vm.$emit('openTask', taskA.key)
      await flushPromises()
      const frame = popup().get('[role="dialog"]').element
      await popup().get('[aria-label="Task tickets"] button').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.ticket).toBe(ticketA.key)
      await popup().get('[aria-label="Next ticket"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.ticket).toBe(second.key)
      expect(popup().get('[role="dialog"]').element).toBe(frame)
      expect(popup().get('[aria-current="step"]').text()).toContain(second.title)
      expect(popup().get('[aria-label="Next ticket"]').attributes('disabled')).toBeDefined()
      await popup().get('[aria-label="Previous ticket"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.ticket).toBe(ticketA.key)
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ detail: taskA.key })
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({})
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({})
      expect(popup().find('[role="dialog"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([
    ['stopped', 'in-progress', 'Stopped'],
    ['backlog', 'not-started', 'Backlog'],
    ['todo', 'not-started', 'Todo'],
    ['done', 'complete', 'Done'],
  ] as const)('shows and searches the projected %s status and still matches the lifecycle', async (board_column, status, label) => {
    dataMock([{ ...taskA, status, board_column }], [ticketA])
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a', false, true)
    try {
      await wrapper.get('[aria-label="Selected task"]').trigger('click')
      await flushPromises()
      const search = popup().get('input[aria-label="Search options"]')
      for (const term of [label, status]) {
        await search.setValue(term)
        expect(popup().findAll('[role="option"]')).toHaveLength(1)
        expect(popup().get('[role="option"]').findAll('.ui-select__right-chip').map(chip => chip.text())).toEqual([label])
      }
    } finally { wrapper.unmount() }
  })

  it('keeps one searchable status, title, ID, progress and selected check per task', async () => {
    dataMock()
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a', false, true)
    try {
      await wrapper.get('[aria-label="Selected task"]').trigger('click')
      await flushPromises()
      const selected = popup().get('[role="option"][aria-selected="true"]')
      expect(selected.text().match(/In progress/gi)).toHaveLength(1)
      expect(selected.text()).toContain('#1 Alpha task')
      expect(selected.text()).toContain('0/1')
      expect(selected.find('svg').exists()).toBe(true)
      const search = popup().get('input[aria-label="Search options"]')
      for (const term of ['in progress', '#1', 'alpha task']) {
        await search.setValue(term)
        expect(popup().findAll('[role="option"]')).toHaveLength(1)
        expect(popup().get('[role="option"]').text()).toContain('Alpha task')
      }
    } finally { wrapper.unmount() }
  })

  it('retires the index and open inspection on denial and ignores an older full read', async () => {
    const { wrapper, board, dialog } = await render()
    try {
      let finish!: (value: TrackerSnapshot) => void
      mocks.callOperation.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      board().vm.$emit('openTask', taskA.key)
      await flushPromises()
      expect(dialog().props('loading')).toBe(true)
      mocks.callOperation.mockRejectedValueOnce(new ApiError('No access', 403, {}))
      await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
      await flushPromises()
      finish(trackerSnapshot([taskA], [ticketA]))
      await flushPromises()
      expect(board().props('rows')).toEqual([])
      expect(dialog().props('task')).toBeNull()
      expect(dialog().props('loading')).toBe(false)
      expect(dialog().props('error')).toBeTruthy()
      dialog().vm.$emit('retry')
      await flushPromises()
      expect(dialog().props('task')?.key).toBe(taskA.key)
      expect(board().props('rows')).toHaveLength(2)
    } finally { wrapper.unmount() }
  })

  it.each(['board', 'graph'])('keeps a real %s read failure stale until its replacement succeeds', async view => {
    const { wrapper } = await render(`/projects/7/tasks${view === 'graph' ? '?view=graph&task=task-a' : ''}`)
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = { projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 1, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true }
      stream.onFrame(Date.now()); stream.onUsage(frame); await flushPromises()
      const normal = mocks.callOperation.getMockImplementation()!
      const owns = (name: string, args: Record<string, unknown>) => name === 'tracker.get' && (view === 'board' ? args.task_index_only : args.include_graph)
      mocks.callOperation.mockImplementation((name, args) => owns(name, args) ? Promise.reject(new Error('Metric read failed')) : normal(name, args))
      stream.onUsage(frame); await new Promise(resolve => setTimeout(resolve, 45)); await flushPromises()
      expect(wrapper.findAll('[data-feed]').map(probe => probe.text())).toContain('reconnecting')
      const pending: (() => void)[] = []
      mocks.callOperation.mockImplementation(async (name, args) => {
        if (owns(name, args)) await new Promise<void>(resolve => pending.push(resolve))
        return normal(name, args)
      })
      stream.onFrame(Date.now()); stream.onUsage(frame)
      await new Promise(resolve => setTimeout(resolve, 45)); await flushPromises()
      expect(pending.length).toBeGreaterThan(0)
      expect(wrapper.findAll('[data-feed]').map(probe => probe.text())).toContain('reconnecting')
      pending.forEach(resolve => resolve()); await flushPromises()
      expect(wrapper.findAll('[data-feed]').map(probe => probe.text())).toContain('live')
    } finally { wrapper.unmount() }
  })
  it.each(['board', 'graph'])('keeps healthy %s feed Live during delayed metric demand and usage refresh', async view => {
    const { wrapper, board } = await render(`/projects/7/tasks${view === 'graph' ? '?view=graph&task=task-a' : ''}`)
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = { projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 1, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true }
      stream.onFrame(Date.now()); stream.onUsage(frame)
      await flushPromises()
      const state = () => wrapper.findAll('[data-feed]').map(probe => probe.text())
      expect(state()).toContain('live')
      const normal = mocks.callOperation.getMockImplementation()!
      let delayed = true
      const pending: (() => void)[] = []
      mocks.callOperation.mockImplementation(async (name, args) => {
        if (name === 'tracker.get' && delayed) await new Promise<void>(resolve => pending.push(resolve))
        return normal(name, args)
      })
      if (view === 'board') board().vm.$emit('metricDemand', ['task-a'])
      else wrapper.findComponent({ name: 'TrackerGraphPanel' }).vm.$emit('metricDemand', ['ticket-a'])
      for (let i = 0; i < 6; i++) {
        stream.onFrame(Date.now()); stream.onUsage(frame)
        await flushPromises()
        expect(state()).not.toContain('reconnecting')
      }
      await new Promise(resolve => setTimeout(resolve, 40))
      expect(pending.length).toBeGreaterThan(0)
      expect(state()).toContain('live')
      delayed = false; pending.forEach(resolve => resolve()); await flushPromises()
      expect(state()).not.toContain('reconnecting')
      stream.onDisconnect(); await flushPromises()
      expect(state()).toContain('reconnecting')
      stream.onFrame(Date.now()); await flushPromises()
      expect(state()).toContain('reconnecting')
      stream.onUsage(frame); await flushPromises()
      expect(state()).toContain('live')
    } finally { wrapper.unmount() }
  })
  it('scopes queue controls and isolates open, refresh and save from Board and Graph hydration', async () => {
    const normal = mocks.callOperation.getMockImplementation()!
    const capacity = (id: number, limit = 3) => ({ scope: 'project', supported_min: 1, supported_max: 32,
      projects: [{ project_id: id, project_name: `Project ${id}`, project_slug: `project-${id}`, configured_limit: limit, running_count: 4, queued_count: 2 }] })
    mocks.callOperation.mockImplementation(async (name, args, options) => name === 'tracker.deliveryCapacity'
      ? capacity(Number(args.project_id)) : name === 'tracker.setDeliveryCapacity' ? { data: capacity(7, 2) } : normal(name, args, options))
    const { wrapper, router } = await render('/projects/7/tasks', false, false, false, true)
    try {
      expect(mocks.callOperation.mock.calls.some(([name]) => name === 'tracker.deliveryCapacity')).toBe(false)
      const before = mocks.callOperation.mock.calls.length
      await wrapper.get('[data-popover-trigger]').trigger('click'); await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(1)
      expect(wrapper.get('tbody tr').text()).toContain('Project 7')
      await wrapper.get('input[type="number"]').setValue(2)
      await wrapper.get('form').trigger('submit'); await flushPromises()
      const control = wrapper.findComponent({ name: 'DeliveryCapacityControl' })
      await (control.vm as unknown as { refresh: () => Promise<void> }).refresh()
      expect(mocks.callOperation.mock.calls.slice(before)).toEqual([
        ['tracker.deliveryCapacity', { project_id: 7 }],
        ['tracker.setDeliveryCapacity', { updates: [{ project_id: 7, max_concurrent_tasks: 2 }] }],
      ])
      await wrapper.get('[data-popover-trigger]').trigger('click'); await flushPromises()
      await wrapper.get('input[type="number"]').setValue(12)
      await router.push('/projects/8/tasks'); await flushPromises()
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
      await wrapper.get('[data-popover-trigger]').trigger('click'); await flushPromises()
      expect(wrapper.get('tbody tr').text()).toContain('Project 8')
      expect(wrapper.get('tbody tr').text()).not.toContain('Project 7')
      expect((wrapper.get('input[type="number"]').element as HTMLInputElement).value).toBe('3')
    } finally { wrapper.unmount() }
  })
  it.each(['graph-usage-first', 'graph-event-first', 'board-usage-first', 'board-event-first'])('review probe: accepts a newer UI revision in %s without reporting a stale successful read', async mode => {
    const { wrapper, controls } = await render(mode.startsWith('graph') ? '/projects/7/tasks?view=graph&task=task-a' : '/projects/7/tasks')
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = (rev: number) => ({ projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true })
      stream.onUsage(frame(1))
      await flushPromises()
      const normal = mocks.callOperation.getMockImplementation()!
      mocks.callOperation.mockImplementation(async (name, args) => {
        const result = await normal(name, args)
        if (name !== 'tracker.get') return result
        return { ...result, projection: 'ui', metric_demand: args.metric_demand,
          tracker: { ...result.tracker, rev: 2 },
          tasks: result.tasks.map((task: TrackerTask) => ({ ...task, title: task.key === 'task-a' ? 'Fresh task title' : task.title })) }
      })
      if (mode.endsWith('event-first')) stream.onEvent({ id: 2, project_id: 7, event_type: 'tracker.tasks.changed', metadata_json: {
        tracker_id: 1, rev: 2, affected_task_keys: ['task-a'], affected_tasks: [{ task_id: 1, task_key: 'task-a', changed_fields: ['title'], url_path: '/projects/7/tasks?detail=task-a' }],
      } })
      stream.onUsage(frame(2))
      await new Promise(resolve => setTimeout(resolve, 100))
      await flushPromises()
      expect.soft(wrapper.text(), 'successful revision 2 responses must not become a stale-response error').not.toContain('older than the saved change')
      expect.soft(controls().props('taskOptions').find((task: { value: string }) => task.value === 'task-a')).toMatchObject({ label: expect.stringContaining('Fresh task title') })
      controls().vm.$emit('refresh')
      await flushPromises()
      expect(wrapper.text(), 'manual recovery must remain usable').not.toContain('older than the saved change')
      expect(controls().props('taskOptions').find((task: { value: string }) => task.value === 'task-a')).toMatchObject({ label: expect.stringContaining('Fresh task title') })
    } finally { wrapper.unmount() }
  })

  it.each(['revision', 'manual'])('reconciles repeated usage invalidations during a pending %s read without publishing superseded metrics', async trigger => {
    const { wrapper, controls, board } = await render()
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = () => ({ projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 2, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true })
      stream.onUsage({ ...frame(), projects: [{ ...frame().projects[0], rev: 1 }] })
      const read = mocks.callOperation.getMockImplementation()!
      const pending: Array<(value: TrackerSnapshot) => void> = []
      const fresh = { ...trackerSnapshot([{ ...taskA, title: 'Current task' }], []), tracker: { ...trackerSnapshot([], []).tracker, rev: 2 } }
      mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_index_only
        ? pending.length < 3 ? new Promise(resolve => pending.push(resolve)) : Promise.resolve(fresh)
        : read(name, args))
      if (trigger === 'manual') controls().vm.$emit('refresh')
      else stream.onEvent({ id: 2, project_id: 7, event_type: 'tracker.tasks.changed', metadata_json: { rev: 2, task_key: taskA.key } })
      for (let i = 0; i < 20; i++) stream.onUsage(frame())
      expect(pending).toHaveLength(1)
      pending[0]!({ ...fresh, tasks: [{ ...taskA, title: 'Superseded first read' }] })
      await flushPromises()
      expect(pending).toHaveLength(2)
      expect(board().text()).toContain('Alpha task')
      stream.onUsage(frame()) // another real change while the follow-up is pending
      pending[1]!({ ...fresh, tasks: [{ ...taskA, title: 'Superseded second read' }] })
      await flushPromises()
      expect(pending).toHaveLength(3)
      expect(board().text()).toContain('Alpha task')
      pending[2]!(fresh)
      await flushPromises()
      expect(board().text()).toContain('Current task')
      expect(wrapper.text()).not.toContain('older than the saved change')
      await new Promise(resolve => setTimeout(resolve, 100))
      await flushPromises()
      // Three pending reads cover the initial read and two intervening
      // generations; at most one existing settled metric batch also runs.
      expect(mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only).length).toBeLessThanOrEqual(5)
      expect(mocks.stream).toHaveBeenCalledTimes(1)
    } finally { wrapper.unmount() }
  })

  it('rejects a foreign response even when its pending metric generation was invalidated', async () => {
    const { wrapper, controls, board } = await render()
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = { projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 1, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true }
      stream.onUsage(frame)
      let finish!: (value: TrackerSnapshot) => void
      mocks.callOperation.mockImplementation(() => new Promise(resolve => { finish = resolve }))
      controls().vm.$emit('refresh')
      stream.onUsage(frame)
      finish(scoped(trackerSnapshot([{ ...taskA, title: 'Foreign task' }], []), 8))
      await flushPromises()
      expect(wrapper.text()).toContain('scope did not match')
      expect(board().text()).toContain('Alpha task')
      expect(board().text()).not.toContain('Foreign task')
    } finally { wrapper.unmount() }
  })

  it('retains graph content through a metric error and clears that error after a fresh success', async () => {
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a')
    try {
      const normal = mocks.callOperation.getMockImplementation()!
      let fail = true
      mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.include_graph && fail
        ? Promise.reject(new Error('Temporary graph read')) : normal(name, args))
      const stream = mocks.stream.mock.lastCall![0]
      const frame = { projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 1, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true }
      stream.onUsage(frame)
      stream.onUsage(frame)
      await vi.waitFor(() => expect(wrapper.text(), JSON.stringify(mocks.callOperation.mock.calls)).toContain('Temporary graph read'))
      expect(wrapper.findComponent({ name: 'TrackerGraphPanel' }).props('activeTaskTitle')).toBe('Alpha task')
      fail = false
      stream.onUsage(frame)
      await vi.waitFor(() => expect(wrapper.text()).not.toContain('Temporary graph read'))
      expect(wrapper.findComponent({ name: 'TrackerGraphPanel' }).props('activeTaskTitle')).toBe('Alpha task')
    } finally { wrapper.unmount() }
  })
  it('opens Graph with one actual card click and retains task details through the existing menu', async () => {
    const { wrapper, router, board, dialog } = await render('/projects/7/tasks', false, false, true)
    await board().get('[data-task-key="task-a"] .tracker-board__open').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ view: 'graph', task: 'task-a' })
    expect(dialog().props('modelValue')).toBe(false)
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'board')
    await flushPromises()
    await board().get('[data-task-key="task-a"] .tracker-board__priority').trigger('click')
    await board().findAll('[role="menuitem"]').find(item => item.text() === 'Task details')!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-a')
    expect(dialog().props('task').context_json).toEqual(taskA.context_json)
    expect(mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_key === 'task-a' && args.projection !== 'ui')).toHaveLength(1)
    wrapper.unmount()
  })
  it.each(['save-first', 'SSE-first', 'in-flight-covered', 'in-flight-stale'])('reconciles a batch revision once across %s and later independent events', async order => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    const reads: Array<(value: TrackerSnapshot) => void> = []
    let finishSave!: (value: unknown) => void
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return new Promise(resolve => { finishSave = resolve })
      if (name === 'tracker.get' && args.task_index_only) return new Promise(resolve => reads.push(resolve))
      return read(name, args)
    })
    const event = (rev: number) => ({ id: rev, project_id: 7, event_type: 'tracker.tasks.changed', metadata_json: {
      tracker_id: 1, rev, affected_task_keys: [taskA.key, taskB.key],
      affected_tasks: [taskA, taskB].map(task => ({ task_id: task.id, task_key: task.key, changed_fields: ['order_index'], url_path: `/projects/7/tasks?detail=${task.key}` })),
    } })
    const next = (rev: number) => ({ ...trackerSnapshot([{ ...taskA, order_index: 1 }, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 0 }], []), tracker: { ...trackerSnapshot([], []).tracker, rev } })
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    const accepted = { data: { rev: 2, task: taskA, affected_task_keys: [taskA.key, taskB.key], changed: true, replayed: false, idempotency_key: 'test', request_sha256: 'test' }, project_id: 7, run_id: null }
    if (order === 'save-first') {
      finishSave(accepted)
      await flushPromises()
      reads[0]!(next(2))
      await flushPromises()
      onEvent(event(2)) // arrives after the earlier GET completed
    } else {
      onEvent(event(2))
      await flushPromises()
      if (order === 'SSE-first') {
        reads[0]!(next(2))
        await flushPromises()
        finishSave(accepted)
      } else {
        finishSave(accepted)
        await flushPromises()
        reads[0]!(next(order === 'in-flight-stale' ? 1 : 2))
      }
    }
    await flushPromises()
    if (order === 'in-flight-stale') {
      expect(reads).toHaveLength(2)
      reads[1]!(next(2))
      await flushPromises()
    }
    const coveredReads = order === 'in-flight-stale' ? 2 : 1
    expect(reads).toHaveLength(coveredReads)
    expect(board().props('editPending')).toBe(false)
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskB.key, taskA.key])
    expect(wrapper.findComponent({ name: 'UiButton' }).props('loading')).toBe(false)
    onEvent(event(2))
    await flushPromises()
    expect(reads).toHaveLength(coveredReads)
    onEvent(event(3))
    await flushPromises()
    expect(reads).toHaveLength(coveredReads + 1)
    expect(wrapper.findComponent({ name: 'UiButton' }).props('loading')).toBe(false)
    reads.at(-1)!(next(3))
    await flushPromises()
    wrapper.unmount()
  })

  it('matches batch members in Graph, filters foreign/unrelated events and refreshes selected projections once', async () => {
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a&detail=task-a')
    const event = (keys: string[], rev = 2, project = 7) => ({ id: rev, project_id: project, event_type: 'tracker.tasks.changed', metadata_json: {
      rev, affected_task_keys: keys, affected_tasks: keys.map(task_key => ({ task_key })),
    } })
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    const before = mocks.callOperation.mock.calls.length
    onEvent(event(['task-b']))
    onEvent(event(['task-a'], 2, 8))
    await flushPromises()
    expect(mocks.callOperation.mock.calls).toHaveLength(before)
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      const result = await read(name, args)
      return name === 'tracker.get' ? { ...result, tracker: { ...result.tracker, rev: 2 } } : result
    })
    onEvent(event(['task-a', 'task-b']))
    await flushPromises()
    const calls = mocks.callOperation.mock.calls.slice(before)
    expect(calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only)).toHaveLength(1)
    expect(calls.filter(([name, args]) => name === 'tracker.get' && args.task_key === 'task-a' && args.include_graph)).toHaveLength(1)
    expect(calls.filter(([name]) => name === 'tracker.taskActivity')).toHaveLength(1)
    onEvent(event(['task-a', 'task-b']))
    await flushPromises()
    expect(mocks.callOperation.mock.calls).toHaveLength(before + calls.length)
    wrapper.unmount()
  })

  it('reuses a covered index while an open inspector obtains its own affected revision', async () => {
    const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a')
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      const result = await read(name, args)
      return name === 'tracker.get' ? { ...result, tracker: { ...result.tracker, rev: 3 } } : result
    })
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    const event = (task_key: string, rev: number) => ({ project_id: 7, event_type: 'tracker.tasks.changed', metadata_json: { rev, affected_tasks: [{ task_key }] } })
    const before = mocks.callOperation.mock.calls.length
    onEvent(event('task-b', 2))
    await flushPromises()
    expect(mocks.callOperation.mock.calls.slice(before).filter(([name, args]) => name === 'tracker.get' && args.task_key)).toHaveLength(0)
    onEvent(event('task-a', 3))
    await flushPromises()
    const calls = mocks.callOperation.mock.calls.slice(before)
    expect(calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only)).toHaveLength(1)
    expect(calls.filter(([name, args]) => name === 'tracker.get' && args.task_key === 'task-a')).toHaveLength(1)
    expect(dialog().props('task').key).toBe('task-a')
    wrapper.unmount()
  })

  it.each([['graph', 1], ['graph', 2], ['detail', 1], ['detail', 2]] as const)('reuses a pending %s response at revision %s or rereads only when older', async (kind, obtainedRevision) => {
    const read = mocks.callOperation.getMockImplementation()!
    const focused: Array<(value: TrackerSnapshot) => void> = []
    let revision = 1
    mocks.callOperation.mockImplementation(async (name, args) => {
      if (name === 'tracker.get' && args.task_key && (kind === 'graph' ? args.include_graph : !args.include_graph)) return new Promise(resolve => focused.push(resolve))
      const result = await read(name, args)
      return name === 'tracker.get' ? { ...result, tracker: { ...result.tracker, rev: revision } } : result
    })
    const { wrapper } = await render(kind === 'graph' ? '/projects/7/tasks?view=graph&task=task-a' : '/projects/7/tasks?detail=task-a')
    expect(focused).toHaveLength(1)
    revision = 2
    const event = { project_id: 7, event_type: 'tracker.tasks.changed', metadata_json: { rev: 2, affected_tasks: [{ task_key: 'task-a' }] } }
    mocks.stream.mock.calls.at(-1)![0].onEvent(event)
    await flushPromises()
    expect(focused).toHaveLength(1)
    const response = (rev: number) => { const next = trackerSnapshot([taskA], [ticketA], kind === 'graph'); next.tracker.rev = rev; return next }
    focused[0]!(response(obtainedRevision))
    await flushPromises()
    if (obtainedRevision === 1) {
      expect(focused).toHaveLength(2)
      focused[1]!(response(2))
      await flushPromises()
    }
    mocks.stream.mock.calls.at(-1)![0].onEvent(event)
    await flushPromises()
    expect(focused).toHaveLength(obtainedRevision === 1 ? 2 : 1)
    wrapper.unmount()
  })

  it('shows loading for explicit refresh while a background read leaves controls and cards available', async () => {
    const { wrapper, board, controls, dialog } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    const reads: Array<(value: TrackerSnapshot) => void> = []
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_index_only
      ? new Promise(resolve => reads.push(resolve)) : read(name, args))
    mocks.stream.mock.calls.at(-1)![0].onEvent({ project_id: 7, event_type: 'tracker.task.changed', metadata_json: { task_key: taskA.key } })
    await flushPromises()
    const refresh = () => wrapper.findAllComponents({ name: 'UiButton' }).find(button => button.text().includes('Refresh'))!
    expect(refresh().props('loading')).toBe(false)
    await board().get('button').trigger('click')
    await flushPromises()
    expect(dialog().props('modelValue')).toBe(true)
    controls().vm.$emit('refresh')
    reads[0]!(trackerSnapshot([taskA, taskB], []))
    await flushPromises()
    expect(refresh().props('loading')).toBe(true)
    reads[1]!(trackerSnapshot([taskA, taskB], []))
    await flushPromises()
    expect(refresh().props('loading')).toBe(false)
    wrapper.unmount()
  })

  it('wires the shared list through the real Board and save owner, with one filtered intent and rejection recovery', async () => {
    const records = [
      trackerTask({ key: 'a', id: 1, title: 'Visible first', order_index: 0 }),
      trackerTask({ key: 'hidden-one', id: 2, title: 'Hidden one', order_index: 1 }),
      trackerTask({ key: 'hidden-two', id: 3, title: 'Hidden two', order_index: 2 }),
      trackerTask({ key: 'b', id: 4, title: 'Visible second', order_index: 3 }),
      trackerTask({ key: 'c', id: 5, title: 'Visible third', order_index: 4 }),
    ]
    dataMock(records, [])
    const read = mocks.callOperation.getMockImplementation()!
    let finish!: (value: unknown) => void
    mocks.callOperation.mockImplementation((name, args, options) => name === 'tracker.reorderTask'
      ? new Promise(resolve => { finish = resolve }) : read(name, args, options))
    saveBoardFilters(7, { clauses: [{ field: 'text', value: 'Visible' }], completed: 'all', hideEmptyColumns: false })
    const { wrapper, board } = await render('/projects/7/tasks', false, false, true)
    const order = () => board().findAll('[data-task-key]').map(card => card.attributes('data-task-key'))
    expect(order()).toEqual(['a', 'b', 'c'])
    await board().get('[data-reorder-handle]').trigger('click')
    await board().findAll('[role="menuitem"]').find(action => action.text() === 'Move to bottom')!.trigger('click')
    await flushPromises()
    expect(order()).toEqual(['b', 'c', 'a'])
    const writes = () => mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.reorderTask')
    expect(writes()).toHaveLength(1)
    expect(writes()[0]![1]).toMatchObject({ project_id: 7, task_key: 'a', anchor_task_key: 'c', placement: 'after', expected_status: 'in-progress' })
    // The existing read owner receives the canonical full-column order; hidden
    // records were never supplied as a replacement list to the write operation.
    records.forEach((record, i) => { record.order_index = [4, 0, 1, 2, 3][i]! })
    finish({ data: {} })
    await flushPromises()
    expect(order()).toEqual(['b', 'c', 'a'])
    expect(records.filter(record => record.key.startsWith('hidden')).map(record => record.key)).toEqual(['hidden-one', 'hidden-two'])
    expect(document.activeElement).toBe(board().get('[data-task-key="a"] [data-reorder-handle]').element)
    mocks.callOperation.mockImplementation((name, args, options) => name === 'tracker.reorderTask'
      ? Promise.reject(new ApiError('conflict', 409, {})) : read(name, args, options))
    await board().get('[data-task-key="a"] [data-reorder-handle]').trigger('click')
    await board().findAll('[role="menuitem"]').find(action => action.text() === 'Move to top')!.trigger('click')
    await flushPromises()
    expect(writes()).toHaveLength(2)
    expect(order()).toEqual(['b', 'c', 'a'])
    expect(board().get('[role="alert"]').text()).toContain('Could not save task')
    expect(board().findAll('[data-reorder-handle][disabled]')).toHaveLength(0)
    wrapper.unmount()
  })
  it('coalesces 294 rank events into an in-flight read and one latest read, retaining usable Board content', async () => {
    const { wrapper, board, controls } = await render()
    const instance = board().vm
    const read = mocks.callOperation.getMockImplementation()!
    const pending: Array<(value: TrackerSnapshot) => void> = []
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_index_only
      ? new Promise(resolve => pending.push(resolve)) : read(name, args))
    const before = mocks.callOperation.mock.calls.length
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    for (let id = 1; id <= 294; id++) onEvent({ id, event_type: 'tracker.task.changed', metadata_json: { task_key: taskA.key } })
    await flushPromises()
    expect(pending).toHaveLength(1)
    expect(board().vm).toBe(instance)
    expect(board().text()).toContain('Alpha task')
    expect(board().props('editPending')).toBe(false)
    controls().vm.$emit('update:filter', { field: 'search', operator: 'is', value: 'Alpha' })
    await flushPromises()
    pending[0]!(trackerSnapshot([taskA, taskB], []))
    await flushPromises()
    expect(pending).toHaveLength(2)
    pending[1]!(trackerSnapshot([{ ...taskA, title: 'Alpha latest' }, taskB], []))
    await flushPromises()
    expect(mocks.callOperation.mock.calls.length - before).toBe(2)
    expect(board().text()).toContain('Alpha latest')
    wrapper.unmount()
  })

  it('reports save success separately from refresh failure, then reconciles by read without another mutation', async () => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board, controls } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return Promise.resolve({ data: {} })
      if (name === 'tracker.get' && args.task_index_only) return Promise.reject(new Error('Read offline'))
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    await flushPromises()
    expect(board().props('editPending')).toBe(false)
    expect(board().props('editError')).toContain('Task saved')
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskB.key, taskA.key])
    mocks.callOperation.mockImplementation(read)
    controls().vm.$emit('refresh')
    await flushPromises()
    expect(board().props('editError')).toBeNull()
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskA.key, taskB.key])
    expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.reorderTask')).toHaveLength(1)
    wrapper.unmount()
  })

  it('retains the accepted revision across read errors and rejects a stale manual retry', async () => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board, controls } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return Promise.resolve({ data: { rev: 2 } })
      if (name === 'tracker.get' && args.task_index_only) return Promise.reject(new Error('Read offline'))
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    await flushPromises()
    expect(board().props('editError')).toContain('Task saved')
    mocks.callOperation.mockImplementation(read) // stale revision 1
    controls().vm.$emit('refresh')
    await flushPromises()
    expect(wrapper.text()).toContain('older than the saved change')
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskB.key, taskA.key])
    mocks.callOperation.mockImplementation(async (name, args) => {
      const result = await read(name, args)
      return name === 'tracker.get' ? { ...result, tracker: { ...result.tracker, rev: 2 } } : result
    })
    controls().vm.$emit('refresh')
    await flushPromises()
    expect(board().props('editError')).toBeNull()
    expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.reorderTask')).toHaveLength(1)
    wrapper.unmount()
  })

  it('discards an old project burst and pending save while the next project remains interactive', async () => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, router, board } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    let finishRead!: (value: TrackerSnapshot) => void
    let finishSave!: (value: unknown) => void
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return new Promise(resolve => { finishSave = resolve })
      if (name === 'tracker.get' && args.project_id === 7) return new Promise(resolve => { finishRead = resolve })
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    for (let id = 1; id <= 294; id++) onEvent({ id, event_type: 'tracker.task.changed', metadata_json: { task_key: taskA.key } })
    await flushPromises()
    await router.push('/projects/8/tasks')
    await flushPromises()
    expect(board().props('editPending')).toBe(false)
    const requests = mocks.callOperation.mock.calls.length
    finishRead(trackerSnapshot([{ ...taskA, title: 'Stale project' }], []))
    finishSave({ data: {} })
    await flushPromises()
    expect(board().text()).not.toContain('Stale project')
    expect(mocks.callOperation).toHaveBeenCalledTimes(requests)
    board().vm.$emit('openTask', taskA.key)
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe(taskA.key)
    wrapper.unmount()
  })

  it('shares save reconciliation with burst reads, retaining the optimistic move until the latest read', async () => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board } = await render()
    const reads: Array<(value: TrackerSnapshot) => void> = []
    let finishSave!: (value: unknown) => void
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return new Promise(resolve => { finishSave = resolve })
      if (name === 'tracker.get' && args.task_index_only) return new Promise(resolve => reads.push(resolve))
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    for (let id = 1; id <= 294; id++) onEvent({ id, event_type: 'tracker.task.changed', metadata_json: { task_key: taskA.key } })
    finishSave({ data: {} })
    await flushPromises()
    expect(reads).toHaveLength(1)
    reads[0]!(trackerSnapshot([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], []))
    await flushPromises()
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskB.key, taskA.key])
    expect(reads).toHaveLength(2)
    // A later burst may queue another read, but must not prolong this edit.
    onEvent({ id: 295, event_type: 'tracker.task.changed', metadata_json: { task_key: taskA.key } })
    reads[1]!(trackerSnapshot([{ ...taskA, order_index: 1 }, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 0 }], []))
    await flushPromises()
    expect(reads).toHaveLength(3)
    expect(board().props('editPending')).toBe(false)
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual([taskB.key, taskA.key])
    expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.reorderTask')).toHaveLength(1)
    reads[2]!(trackerSnapshot([{ ...taskA, order_index: 1 }, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 0 }], []))
    await flushPromises()
    wrapper.unmount()
  })

  it('settles Board edits while the separately loading graph stays slow', async () => {
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board, router } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    let finishSave!: (value: unknown) => void
    const graphs: Array<(value: TrackerSnapshot) => void> = []
    mocks.callOperation.mockImplementation((name, args) => {
      if (name === 'tracker.reorderTask') return new Promise(resolve => { finishSave = resolve })
      if (name === 'tracker.get' && args.include_graph) return new Promise(resolve => graphs.push(resolve))
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    await router.push({ query: { view: 'graph', task: taskA.key } })
    await flushPromises()
    expect(graphs).toHaveLength(1)
    finishSave({ data: {} })
    await flushPromises()
    expect(graphs).toHaveLength(1) // The pending same-task read is shared.
    expect(board().props('editPending')).toBe(false)
    wrapper.unmount()
    const requests = mocks.callOperation.mock.calls.length
    for (const finish of graphs) finish(trackerSnapshot([taskA], [], true))
    await flushPromises()
    expect(mocks.callOperation).toHaveBeenCalledTimes(requests)
  })

  it('settles an acknowledged save after a refresh deadline and supports a later successful edit', async () => {
    vi.useRealTimers()
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    dataMock([taskA, { ...taskB, status: taskA.status, board_column: taskA.board_column, order_index: 1 }], [])
    const { wrapper, board, controls } = await render()
    const read = mocks.callOperation.getMockImplementation()!
    const signals: AbortSignal[] = []
    mocks.callOperation.mockImplementation((name, args, options) => {
      if (name === 'tracker.reorderTask' || name === 'tracker.updateTaskPriority') return Promise.resolve({ data: {} })
      if (name === 'tracker.get' && args.task_index_only) return new Promise((_resolve, reject) => {
        const signal = options.signal
        signals.push(signal)
        signal.addEventListener('abort', () => reject(signal.reason), { once: true })
      })
      return read(name, args)
    })
    board().vm.$emit('move', { taskKey: taskA.key, anchorKey: taskB.key, placement: 'after' })
    await flushPromises()
    expect(board().props('editPendingColumns')).toEqual(['in-progress'])
    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(signals.map(signal => signal.aborted)).toEqual([true])
    expect(board().props('editPending')).toBe(false)
    expect(board().props('editError')).toContain('Task saved')
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.updateTaskPriority' ? Promise.resolve({ data: {} }) : read(name, args))
    controls().vm.$emit('refresh')
    await flushPromises()
    expect(board().props('editError')).toBeNull()
    board().vm.$emit('priority', { taskKey: taskA.key, priority: 'p0' })
    await flushPromises()
    expect(board().props('editPending')).toBe(false)
    expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.updateTaskPriority')).toHaveLength(1)
    expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.reorderTask')).toHaveLength(1)
    wrapper.unmount()
  })

  it('owns initial inspection reads, task-switch invalidation, live refresh and close cleanup', async () => {
    const fallback = mocks.callOperation.getMockImplementation()!
    const late: Array<(value: unknown) => void> = []
    let revision = 1
    const page = (taskKey: string, sourceId: number) => ({
      project_id: 7, task_key: taskKey,
      items: [{ source_kind: 'project_event', source_id: sourceId }],
      next_cursor: null, coverage: 'Recorded sources', warnings: [],
    })
    mocks.callOperation.mockImplementation((operation: string, args: Record<string, unknown>) => {
      if (operation !== 'tracker.taskActivity' && operation !== 'tracker.taskResults') return fallback(operation, args)
      if (args.task_key === taskA.key) return new Promise(resolve => { late.push(resolve) })
      return Promise.resolve(page(taskB.key, revision))
    })
    const { wrapper, router, dialog } = await render('/projects/7/tasks?detail=task-a')
    expect(late).toHaveLength(2)
    expect(dialog().props('results')).toMatchObject({ items: [], loading: true })
    await router.push({ query: { detail: taskB.key } })
    await flushPromises()
    expect(dialog().props('results').items[0].source_id).toBe(1)
    expect(dialog().props('activity').items[0].source_id).toBe(1)
    for (const resolve of late) resolve(page(taskA.key, 99))
    await flushPromises()
    expect(dialog().props('results').items[0].source_id).toBe(1)
    expect(dialog().props('activity').items[0].source_id).toBe(1)
    revision = 2
    mocks.stream.mock.calls.at(-1)![0].onEvent({ id: 9910, event_type: 'tracker.task.updated', metadata_json: { task_key: taskB.key } })
    await flushPromises()
    expect(dialog().props('results').items[0].source_id).toBe(2)
    expect(dialog().props('activity').items[0].source_id).toBe(2)
    await router.push({ query: {} })
    await flushPromises()
    expect(dialog().props('results')).toMatchObject({ items: [], loaded: false, loading: false })
    expect(dialog().props('activity')).toMatchObject({ items: [], loaded: false, loading: false })
    wrapper.unmount()
  })

  it('retains visible inert Board content, filter and scroll while the popup pages real reads, then restores its opener on Escape', async () => {
    saveBoardFilters(7, { ...defaultBoardFilters(), clauses: [{ field: 'text', value: 'Alpha' }] })
    const { wrapper, board, router } = await render('/projects/7/tasks', true)
    const instance = board().vm
    const workspace = wrapper.get<HTMLElement>('.tracker-board-workspace').element
    workspace.scrollTop = 123
    const opener = board().get('button')
    ;(opener.element as HTMLElement).focus()
    await opener.trigger('click')
    await flushPromises()
    expect(board().vm).toBe(instance)
    expect(wrapper.get('.tracker-board-workspace').attributes('style')).not.toContain('display: none')
    expect(wrapper.get('.tracker-page-shell').attributes('inert')).toBeDefined()
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.taskResults', expect.objectContaining({ project_id: 7, task_key: taskA.key }))
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.taskActivity', expect.objectContaining({ project_id: 7, task_key: taskA.key }))
    await popup().get('[role="dialog"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual(['task-a'])
    expect(wrapper.get('.tracker-page-shell').attributes('inert')).toBeUndefined()
    expect(workspace.scrollTop).toBe(123)
    expect(document.activeElement).toBe(opener.element)
    wrapper.unmount()
  })

  it('passes the actual selected workflow link to the Graph header abort action and refreshes the existing projection', async () => {
    dataMock([{ ...taskA, source_kind: 'workflow', source_json: { run_plan_id: 321 } }], [ticketA])
    const { wrapper, controls } = await render('/projects/7/tasks?view=graph&task=task-a')
    expect(controls().props('abortTarget')).toMatchObject({ projectId: 7, runPlanId: 321, title: 'Alpha task', automated: false })
    const before = mocks.callOperation.mock.calls.length
    controls().vm.$emit('refresh')
    await flushPromises()
    expect(mocks.callOperation.mock.calls.length).toBeGreaterThan(before)
    wrapper.unmount()
  })
  it('keeps the actual 300-node graph session layout stable through selection, stream metrics and highlight expiry', async () => {
    const tickets = Array.from({ length: 300 }, (_, index) => ({ ...ticketA, id: index + 100, key: `scale-${index}` }))
    dataMock([taskA], tickets)
    const normal = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (operation, args) => {
      const result = await normal(operation, args)
      if (operation === 'tracker.get' && args.task_key && result.graph) {
        result.graph.nodes = [{ id: 'task:task-a', type: 'task', parent_id: null, data: {}, label: 'Alpha', status: 'in-progress', lane_key: 'implementation', priority_key: 'p2' },
          ...tickets.map((ticket, index) => ({ id: `ticket:${ticket.key}`, type: 'ticket', parent_id: 'task:task-a', data: { order_index: index }, label: ticket.title, status: ticket.status, lane_key: ticket.lane_key, priority_key: ticket.priority_key }))]
        result.graph.edges = tickets.slice(1).map((ticket, index) => ({ id: `edge-${index}`, type: 'dependency', source: `ticket:scale-${Math.floor(index / 2)}`, target: `ticket:${ticket.key}`, label: null, data: {} }))
      }
      return result
    })
    const layout = vi.spyOn(dagre, 'layout')
    const timerHost: { setTimeout: (handler: TimerHandler, delay?: number, ...args: unknown[]) => number } = window
    const nativeTimeout = timerHost.setTimeout.bind(timerHost)
    const expiries: (() => void)[] = []
    const timeout = vi.spyOn(timerHost, 'setTimeout').mockImplementation((handler, delay, ...args) => {
      if (delay === 4500 && typeof handler === 'function') expiries.push(() => handler(...args))
      return nativeTimeout(handler, delay, ...args)
    })
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a')
    try {
      const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
      expect(graph().props('flow').nodes).toHaveLength(300)
      expect(layout).toHaveBeenCalledTimes(1)
      layout.mockClear()
      const positions = graph().props('flow').nodes.map((node: { position: unknown }) => node.position)
      const dependent = graph().props('flow').nodes.find((node: { id: string }) => node.id === 'ticket:scale-1')
      graph().vm.$emit('nodeClick', { event: new MouseEvent('click'), node: dependent })
      await flushPromises()
      expect(graph().props('selectionStats')).toContain('1 dependency')
      graph().vm.$emit('nodeClick', { event: new MouseEvent('click'), node: graph().props('flow').nodes[0] })
      const stream = mocks.stream.mock.calls.at(-1)![0]
      stream.onUsage({ tasks: [], tickets: [{ key: 'scale-0', agent_stats: agentStatsFixture().totals, active_execution: null }] })
      stream.onEvent({ id: 9001, event_type: 'tracker.ticket.updated', metadata_json: { task_key: 'task-a', ticket_key: 'scale-0', rev: 1 } })
      await flushPromises()
      await vi.waitFor(() => expect(expiries).toHaveLength(2))
      expect(graph().props('flow').nodes.find((node: { id: string }) => node.id === 'ticket:scale-0').data.recentlyUpdated).toBe(true)
      expect(graph().props('flow').nodes.map((node: { position: unknown }) => node.position)).toEqual(positions)
      expect(layout).not.toHaveBeenCalled()
      // Execute the actual renewed expiry callback; no layout may run there.
      expiries.at(-1)!(); await flushPromises()
      expect(graph().props('flow').nodes.find((node: { id: string }) => node.id === 'ticket:scale-0').data.recentlyUpdated).toBe(false)
      expect(layout).not.toHaveBeenCalled()
    } finally { wrapper.unmount(); timeout.mockRestore(); layout.mockRestore() }
  })

  it('patches usage projections across Board, Graph and open details without another tracker load', async () => {
    dataMock([taskA], [ticketA], true)
    const { wrapper, board, dialog } = await render('/projects/7/tasks?view=graph&task=task-a&detail=task-a')
    const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
    const requests = mocks.callOperation.mock.calls.length
    const metrics = agentStatsFixture().totals
    mocks.stream.mock.calls.at(-1)![0].onUsage({ tasks: [{ key: taskA.key, agent_stats: metrics, active_execution: null }], tickets: [{ key: ticketA.key, agent_stats: metrics, active_execution: null }] })
    await flushPromises()
    expect(board().props('rows')[0].task.agent_stats).toEqual(metrics)
    expect(graph().props('flow').nodes[0].data.agentStats).toEqual(metrics)
    expect(dialog().props('task').agent_stats).toEqual(metrics)
    expect(dialog().props('tickets')[0].agent_stats).toEqual(metrics)
    expect(mocks.callOperation).toHaveBeenCalledTimes(requests)
    wrapper.unmount()
  })
  it('refreshes actual invocation identity through the existing stream with unchanged ticket status', async () => {
    dataMock([taskA], [{ ...ticketA, status: 'in-progress' }], true)
    const { wrapper, board, dialog } = await render('/projects/7/tasks?view=graph&task=task-a')
    const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
    graph().vm.$emit('node-click', { event: { stopPropagation: vi.fn() }, node: graph().props('flow').nodes[0] })
    graph().vm.$emit('openSelectedDetail')
    await flushPromises()
    for (const [index, agent, model] of [[1, 'Implementer', 'gpt-6.1-sol'], [2, 'Reviewer', 'gpt-6-astra'], [3, 'Implementer', 'gpt-6.1-sol'], [4, null, null]] as const) {
      const execution = agent ? { live_usage: null, invocation_id: `call-${index}`, agent, model, host_key: 'codex', started_at: `2026-11-08T01:0${index}:00Z`, ticket_key: ticketA.key } : null
      dataMock([{ ...taskA, active_execution: execution }], [{ ...ticketA, status: 'in-progress', active_execution: execution }], true, index + 1)
      mocks.stream.mock.calls.at(-1)![0].onEvent({ id: 10000 + index, event_type: 'tracker.execution.changed', metadata_json: { task_key: taskA.key, ticket_key: ticketA.key } })
      await flushPromises()
      expect(board().props('rows')[0].task.active_execution).toEqual(execution)
      expect(graph().props('flow').nodes[0].data.activeExecution).toEqual(execution)
      expect(wrapper.findComponent({ name: 'TrackerTicketDetailPanel' }).props('ticket').active_execution).toEqual(execution)
      expect(graph().props('flow').nodes[0].data.active).toBe(Boolean(execution))
      expect(graph().props('flow').nodes[0].data.status).toBe('in-progress')
    }
    expect(dialog().props('task')?.status ?? taskA.status).toBe(taskA.status)
    wrapper.unmount()
  })
  it('refreshes stopped delivery in the header, graph and inspector without changing task lifecycle', async () => {
    const delivery = { status: TaskDeliveryStateOutStatus.stopped, ticketKey: ticketA.key, reason: 'Browser access denied.', stop_context: null }
    const automatic = { ...taskA, delivery }
    dataMock([automatic, taskB], [ticketA, ticketB], true)
    const { wrapper, controls, board } = await render('/projects/7/tasks?view=graph&task=task-a')
    const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
    expect(controls().props('taskDelivery')).toEqual({ status: 'stopped', ticketKey: ticketA.key, reason: delivery.reason })
    expect(graph().props('flow').nodes[0].data).toMatchObject({ active: false, deliveryStopped: true })
    expect(board().props('rows').find((row: { key: string }) => row.key === taskA.key).task.status).toBe(taskA.status)
    graph().vm.$emit('node-click', { event: { stopPropagation: vi.fn() }, node: graph().props('flow').nodes[0] })
    graph().vm.$emit('openSelectedDetail')
    await flushPromises()
    expect(wrapper.findComponent({ name: 'TrackerTicketDetailPanel' }).props('parentTask').delivery.status).toBe('stopped')
    const resumed = { ...automatic, delivery: { ...delivery, status: TaskDeliveryStateOutStatus.running } }
    dataMock([resumed, taskB], [ticketA, ticketB], true, 2)
    mocks.stream.mock.calls.at(-1)![0].onEvent({ id: 9902, event_type: 'tracker.task.updated', metadata_json: { task_key: 'task-a' } })
    await flushPromises()
    expect(controls().props('taskDelivery')).toEqual({ status: 'running', ticketKey: ticketA.key, reason: null })
    expect(graph().props('flow').nodes[0].data.deliveryStopped).toBe(false)
    expect(wrapper.findComponent({ name: 'TrackerTicketDetailPanel' }).props('parentTask').delivery.status).toBe('running')
    controls().vm.$emit('taskSelect', 'task-b')
    await flushPromises()
    expect(controls().props('taskDelivery')).toBeNull()
    wrapper.unmount()
  })
  it('keeps board/header totals whole through graph filtering, task switching and live refresh', async () => {
    const alpha = agentStatsFixture().totals
    const beta = structuredClone(alpha)
    beta.reported_usage.total = 12
    const own = structuredClone(alpha)
    own.reported_usage.total = 7
    const automaticTask = { ...taskA, agent_stats: alpha, delivery: { status: TaskDeliveryStateOutStatus.running, ticketKey: null, reason: null, stop_context: null } }
    dataMock([automaticTask, { ...taskB, agent_stats: beta }], [{ ...ticketA, agent_stats: own }, ticketB], true)
    const { wrapper, controls, board } = await render('/projects/7/tasks?view=graph&task=task-a')
    expect(controls().props('taskAgentStats')).toEqual(alpha)
    expect(controls().props('taskAutomated')).toBe(true)
    expect(board().props('rows').find((row: { key: string }) => row.key === 'task-a').task.agent_stats).toEqual(alpha)
    const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
    expect(graph().props('flow').nodes[0].data.agentStats.reported_usage.total).toBe(7)
    expect(graph().props('flow').nodes[0].data.taskAutomated).toBe(true)
    graph().vm.$emit('node-click', { event: { stopPropagation: vi.fn() }, node: graph().props('flow').nodes[0] })
    graph().vm.$emit('openSelectedDetail')
    await flushPromises()
    expect(wrapper.findComponent({ name: 'TrackerTicketDetailPanel' }).props('parentTask')).toMatchObject(automaticTask)
    graph().vm.$emit('apply-filters', ['complete'], [])
    await flushPromises()
    expect(graph().props('flow').nodes).toHaveLength(0)
    expect(controls().props('taskAgentStats')).toEqual(alpha)
    controls().vm.$emit('taskSelect', 'task-b')
    await flushPromises()
    expect(controls().props('taskAgentStats')).toEqual(beta)
    expect(controls().props('taskAutomated')).toBe(false)
    const refreshed = structuredClone(beta)
    refreshed.reported_usage.total = 99
    dataMock([{ ...taskA, agent_stats: alpha }, { ...taskB, agent_stats: refreshed }])
    mocks.stream.mock.calls.at(-1)![0].onEvent({ id: 9901, event_type: 'tracker.ticket.updated', metadata_json: { task_key: 'task-b' } })
    await flushPromises()
    expect(controls().props('taskAgentStats')).toEqual(refreshed)
    expect(board().props('rows').find((row: { key: string }) => row.key === 'task-b').task.agent_stats).toEqual(refreshed)
    wrapper.unmount()
  })

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-10T12:00:00Z'))
    setActivePinia(createPinia())
    sessionStorage.clear()
    localStorage.clear()
    mocks.callOperation.mockReset()
    mocks.close.mockReset()
    mocks.stream.mockReset().mockReturnValue({ close: mocks.close })
    dataMock()
  })
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers() })

  it('restores project-local preferences through plain navigation and remount without query state', async () => {
    const { wrapper, router, controls } = await render()
    controls().vm.$emit('update:filter', { field: 'text', value: 'Alpha' })
    controls().vm.$emit('update:display', { completed: 'none', hideEmptyColumns: true })
    await flushPromises()
    const saved = controls().props('boardFilters')
    expect(router.currentRoute.value.query).toEqual({})
    await router.push('/other')
    await router.push('/projects/7/tasks')
    await flushPromises()
    expect(controls().props('boardFilters')).toEqual(saved)
    await router.push('/projects/8/tasks')
    await flushPromises()
    expect(controls().props('boardFilters')).toMatchObject({ completed: 'past-week', hideEmptyColumns: false })
    controls().vm.$emit('update:filter', { field: 'text', value: 'Beta' })
    await flushPromises()
    await router.push('/projects/7/tasks')
    await flushPromises()
    expect(controls().props('boardFilters')).toEqual(saved)
    wrapper.unmount()
    const reopened = await render()
    expect(reopened.controls().props('boardFilters')).toEqual(saved)
    reopened.wrapper.unmount()
  })

  it('persists all controls and Clear all without navigation history or changing Graph picker order', async () => {
    dataMock([
      { ...taskA, priority_key: 'p0', order_index: 1, source_json: { template_key: 'engineering.delivery' }, owner: 'Operator' },
      { ...taskB, priority_key: 'p2', order_index: 0, created_at: '2026-11-01T12:00:00Z' },
      trackerTask({ id: 3, key: 'aborted', title: 'Aborted task', status: 'aborted', priority_key: 'p0' }),
    ], [ticketA, ticketB])
    const { wrapper, router, controls, board } = await render()
    const push = vi.spyOn(router, 'push')
    const replace = vi.spyOn(router, 'replace')
    const keys = () => board().props('rows').map((row: { key: string }) => row.key)
    expect(keys()).toEqual(['task-b', 'task-a'])
    expect(controls().props('boardFilters').completed).toBe('past-week')
    expect(controls().props('taskOptions').map((option: { value: string }) => option.value)).toEqual(['task-b', 'aborted', 'task-a'])
    controls().vm.$emit('update:filter', { field: 'priority', operator: 'is', values: ['p0'] })
    await flushPromises()
    expect(keys()).toEqual(['task-a'])
    controls().vm.$emit('update:filter', { field: 'workflow', operator: 'is', value: 'engineering.delivery' })
    await flushPromises()
    controls().vm.$emit('update:filter', { field: 'assignee', operator: 'is', value: 'Operator' })
    await flushPromises()
    controls().vm.$emit('update:filter', { field: 'text', value: 'Alpha' })
    await flushPromises()
    controls().vm.$emit('update:display', { hideEmptyColumns: true, completed: 'none' })
    await flushPromises()
    expect(board().props('hideEmptyColumns')).toBe(true)
    expect(router.currentRoute.value.query).toEqual({})
    expect(push).not.toHaveBeenCalled()
    expect(replace).not.toHaveBeenCalled()
    const saved = controls().props('boardFilters')
    await router.push('/other')
    await router.push('/projects/7/tasks')
    await flushPromises()
    expect(controls().props('boardFilters')).toEqual(saved)
    expect(keys()).toEqual(['task-a'])
    controls().vm.$emit('clear')
    await flushPromises()
    expect(keys()).toEqual(['task-b', 'aborted', 'task-a'])
    expect(controls().props('boardFilters')).toMatchObject({ clauses: [], completed: 'all' })
    expect(router.currentRoute.value.query).toEqual({})
    const url = router.currentRoute.value.fullPath
    wrapper.unmount()
    const reloaded = await render(url)
    expect(reloaded.controls().props('boardFilters')).toMatchObject({ clauses: [], completed: 'all' })
    expect(reloaded.board().props('rows')).toHaveLength(3)
    reloaded.wrapper.unmount()
  })

  it('consumes explicit Home intent once, preserving navigation identities and persisting removal', async () => {
    saveBoardFilters(7, { clauses: [{ field: 'text', value: 'conflicting saved search' }], completed: 'none', hideEmptyColumns: true })
    const { wrapper, router, controls } = await render('/projects/7/tasks?work_entry=tickets:complete&detail=task-b&ticket=ticket-b')
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'ticket-status', value: 'complete' })
    expect(router.currentRoute.value.query).toEqual({ detail: 'task-b', ticket: 'ticket-b' })
    controls().vm.$emit('removeFilter', 'ticket-status')
    await flushPromises()
    controls().vm.$emit('update:display', { completed: 'none' })
    await flushPromises()
    controls().vm.$emit('update:filter', { field: 'status', operator: 'is', values: ['done'] })
    await flushPromises()
    expect(controls().props('boardFilters').completed).toBe('all')
    await router.push('/projects/7/tasks?work_entry=tickets:failed')
    await flushPromises()
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'ticket-status', value: 'failed' })
    controls().vm.$emit('removeFilter', 'ticket-status')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    wrapper.unmount()
    const reopened = await render()
    expect(reopened.controls().props('boardFilters')).toEqual(defaultBoardFilters())
    reopened.wrapper.unmount()
  })

  it('ignores superseded filter queries and keeps controls usable with unavailable storage', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('disabled') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    const { wrapper, controls, board } = await render('/projects/7/tasks?search=Beta&status=complete&completed=none&hide_empty=1')
    expect(controls().props('boardFilters')).toEqual(defaultBoardFilters())
    controls().vm.$emit('update:filter', { field: 'text', value: 'Alpha' })
    await flushPromises()
    expect(board().props('rows').map((row: { key: string }) => row.key)).toEqual(['task-a'])
    wrapper.unmount()
    vi.restoreAllMocks()
    localStorage.setItem('stackos:work-board-filters:7', '{')
    const malformed = await render()
    expect(malformed.controls().props('boardFilters')).toEqual(defaultBoardFilters())
    malformed.wrapper.unmount()
  })

  it.each(['graph', 'board'] as const)('preserves inspection after entry cleanup settles during a deferred %s read', async (view) => {
    const { wrapper, router, dialog, controls } = await render(view === 'graph'
      ? '/projects/7/tasks' : '/projects/7/tasks?view=graph&task=task-a', true)
    const read = mocks.callOperation.getMockImplementation()!
    let finish!: () => void
    mocks.callOperation.mockImplementation((name, args, options) => {
      if (name === 'tracker.get' && (view === 'graph' ? args.include_graph : args.task_index_only)) {
        return new Promise(resolve => { finish = () => resolve(read(name, args, options)) })
      }
      return read(name, args, options)
    })
    const query = { ...(view === 'graph' ? { view: 'graph', task: 'task-a' } : {}), detail: 'task-b', ticket: 'ticket-b' }
    try {
      await router.push({ query: { ...query, work_entry: 'tickets:complete' } })
      await flushPromises()
      // Cleanup creates a new route object before the real Graph/index response arrives.
      expect(router.currentRoute.value.query).toEqual(query)
      expect(finish).toBeTypeOf('function')
      expect(dialog().props('task')).toBeNull()
      finish()
      await flushPromises()
      expect(controls().props('viewMode')).toBe(view)
      expect(dialog().props('task')?.key).toBe('task-b')
      expect(dialog().props('ticketKey')).toBe('ticket-b')
      expect(popup().get('[role="dialog"]').text()).toContain('Beta ticket')
      expect(popup().get('[role="dialog"]').text()).not.toContain('no longer available')
    } finally { wrapper.unmount() }
  })

  it('retains the open task and draft when a new filter excludes it', async () => {
    const { wrapper, controls, dialog } = await render('/projects/7/tasks?detail=task-a', true)
    await popup().get('textarea').setValue('Keep my draft')
    controls().vm.$emit('update:filter', { field: 'text', value: 'Beta' })
    await flushPromises()
    expect(dialog().props('task')?.key).toBe('task-a')
    expect(popup().get('textarea').element.value).toBe('Keep my draft')
    wrapper.unmount()
  })

  it('opens the complete task index on Board without selecting a task or fetching all tickets', async () => {
    const { wrapper, router, controls, board } = await render()
    expect(controls().props('viewMode')).toBe('board')
    expect(board().props('rows')).toHaveLength(2)
    expect(router.currentRoute.value.query.task).toBeUndefined()
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', { project_id: 7, task_index_only: true, include_graph: false, projection: 'ui', metric_demand: { task_keys: [], ticket_keys: [] } }, { signal: expect.any(AbortSignal) })
    expect(mocks.callOperation).toHaveBeenCalledTimes(1)
    expect(mocks.stream).toHaveBeenLastCalledWith(expect.objectContaining({ projectId: 7, taskKey: undefined }))
    wrapper.unmount()
    expect(mocks.close).toHaveBeenCalled()
  })

  it('keeps controls available through loading, error and retry, then shows an empty project', async () => {
    let fail!: (error: Error) => void
    mocks.callOperation.mockReturnValue(new Promise((_resolve, reject) => { fail = reject }))
    const { wrapper, board, controls } = await render()
    expect(wrapper.text()).toContain('Loading work')
    expect(controls().exists()).toBe(true)
    fail(new Error('Fixture index unavailable'))
    await flushPromises()
    expect(wrapper.text()).toContain('Fixture index unavailable')
    dataMock([], [])
    await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Fixture index unavailable')
    expect(wrapper.text()).toContain('No tasks yet.')
    expect(board().props('rows')).toEqual([])
    wrapper.unmount()
  })

  it.each([true, false])('announces an unavailable count until retry resolves (empty=%s)', async (empty) => {
    let fail!: (error: Error) => void
    mocks.callOperation.mockReturnValue(new Promise((_resolve, reject) => { fail = reject }))
    const { wrapper } = await render('/projects/7/tasks', false, true)
    const count = () => wrapper.get('.board-filter-bar__count')
    expect(count().text()).toBe('— / — tasks')
    expect(count().attributes('aria-label')).toBe('Task count unavailable')
    fail(new Error('Fixture count unavailable'))
    await flushPromises()
    expect(wrapper.text()).toContain('Fixture count unavailable')
    expect(count().text()).toBe('— / — tasks')
    dataMock(empty ? [] : [taskA, taskB], empty ? [] : [ticketA, ticketB])
    await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    const knownCount = empty ? '0 / 0 tasks' : '2 / 2 tasks'
    expect(count().text()).toBe(knownCount)
    expect(count().attributes('aria-label')).toBeUndefined()
    // A later failed refresh retains the last accepted index, including a known empty result.
    mocks.callOperation.mockReturnValueOnce(new Promise((_resolve, reject) => { fail = reject }))
    await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    expect(count().text()).toBe(knownCount)
    fail(new Error('Fixture refresh unavailable'))
    await flushPromises()
    expect(wrapper.text()).toContain('Fixture refresh unavailable')
    expect(count().text()).toBe(knownCount)
    wrapper.unmount()
  })

  it('opens the clicked task independently of map selection and restores Board filters and mounted scroll region', async () => {
    const { wrapper, router, controls, board, dialog } = await render('/projects/7/tasks?view=graph&task=task-a')
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'board')
    await flushPromises()
    const boardInstance = board().vm
    controls().vm.$emit('update:filter', { field: 'text', value: 'Beta' })
    await flushPromises()
    expect(board().props('rows').map((row: {key: string}) => row.key)).toEqual(['task-b'])
    board().vm.$emit('openTask', 'task-b')
    await flushPromises()
    expect(dialog().props('task')?.key).toBe('task-b')
    expect(dialog().props('tickets').map((ticket: TrackerTicket) => ticket.key)).toEqual(['ticket-b'])
    dialog().vm.$emit('viewDependencies', 'task-b')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ view: 'graph', task: 'task-b' })
    expect(dialog().props('modelValue')).toBe(false)
    expect(wrapper.findComponent({ name: 'TrackerGraphPanel' }).props('activeTaskTitle')).toBe('Beta task')
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'board')
    await flushPromises()
    expect(board().vm).toBe(boardInstance)
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'text', value: 'Beta' })
    expect(board().props('rows')).toHaveLength(1)
    wrapper.unmount()
  })

  it('refreshes the index on Graph return and preserves the mounted Board scroll and URL', async () => {
    dataMock()
    saveBoardFilters(7, { clauses: [{ field: 'text', value: 'Alpha' }], completed: 'all', hideEmptyColumns: false })
    const { wrapper, router, controls, board } = await render()
    const boardElement = board().element as HTMLElement
    boardElement.scrollLeft = 320
    boardElement.scrollTop = 120
    await wrapper.get('[aria-label="Work view"] [role="tab"]:last-child').trigger('click')
    await flushPromises()
    dataMock([{ ...taskA, title: 'Alpha updated from another task', priority_key: 'p0' }, taskB])
    await wrapper.get('[aria-label="Work view"] [role="tab"]:first-child').trigger('click')
    await flushPromises()
    expect(board().element).toBe(boardElement)
    expect(boardElement.scrollLeft).toBe(320)
    expect(boardElement.scrollTop).toBe(120)
    expect(board().props('rows')[0].task.title).toBe('Alpha updated from another task')
    expect(router.currentRoute.value.query).toEqual({})
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'text', value: 'Alpha' })
    expect(controls().props('taskOptions').map((option: { value: string }) => option.value)).toEqual(['task-b', 'task-a'])
    wrapper.unmount()
  })

  it('ignores a late Board-return index after project navigation', async () => {
    const { wrapper, router, board } = await render('/projects/7/tasks?view=graph&task=task-a')
    let finish!: (snapshot: TrackerSnapshot) => void
    const late = new Promise<TrackerSnapshot>(resolve => { finish = resolve })
    const normal = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => args.project_id === 7 && args.task_index_only ? late : normal(name, args))
    await wrapper.get('[aria-label="Work view"] [role="tab"]:first-child').trigger('click')
    await flushPromises()
    await router.push('/projects/8/tasks')
    await flushPromises()
    finish(trackerSnapshot([{ ...taskA, title: 'Old project response' }], []))
    await flushPromises()
    expect(board().props('rows').map((row: { task: TrackerTask }) => row.task.title)).not.toContain('Old project response')
    expect(mocks.stream).toHaveBeenLastCalledWith(expect.objectContaining({ projectId: 8 }))
    wrapper.unmount()
  })

  it('offers every task in the map picker even when Board filters exclude it', async () => {
    saveBoardFilters(7, { ...defaultBoardFilters(), clauses: [{ field: 'text', value: 'Alpha' }] })
    const { wrapper, controls, board } = await render()
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'graph')
    await flushPromises()
    expect(controls().props('taskOptions').map((option: {value: string}) => option.value)).toContain('task-b')
    controls().vm.$emit('taskSelect', 'task-b')
    await flushPromises()
    expect(controls().props('activeTaskKey')).toBe('task-b')
    expect(wrapper.findComponent({ name: 'TrackerGraphPanel' }).props('activeTaskTitle')).toBe('Beta task')
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'board')
    await flushPromises()
    expect(board().props('rows').map((row: {key: string}) => row.key)).toEqual(['task-a'])
    wrapper.unmount()
  })

  it('supports task and ticket inspection, Back and Forward through explicit URL identities', async () => {
    const { wrapper, router, board, dialog } = await render()
    board().vm.$emit('openTask', 'task-b')
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    dialog().vm.$emit('openTicket', ticketB)
    await flushPromises()
    expect(dialog().props('modelValue')).toBe(true)
    expect(dialog().props('ticket')?.key).toBe('ticket-b')
    router.back()
    await vi.waitFor(() => expect(router.currentRoute.value.query.ticket).toBeUndefined())
    expect(dialog().props('modelValue')).toBe(true)
    router.back()
    await vi.waitFor(() => expect(dialog().props('modelValue')).toBe(false))
    router.forward()
    await vi.waitFor(() => expect(dialog().props('task')?.key).toBe('task-b'))
    wrapper.unmount()
  })

  it('defaults direct map entry to the first unfiltered picker task and replaces the route entry', async () => {
    const { wrapper, router, controls } = await render('/projects/7/tasks?view=graph')
    expect(controls().props('activeTaskKey')).toBe('task-b')
    expect(router.currentRoute.value.query.task).toBe('task-b')
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'task-b', include_graph: true }))
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'board')
    await flushPromises()
    sessionStorage.clear()
    controls().vm.$emit('update:filter', { field: 'text', value: 'Alpha' })
    await flushPromises()
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'graph')
    await flushPromises()
    expect(controls().props('activeTaskKey')).toBe('task-b')
    expect(router.currentRoute.value.query.task).toBe('task-b')
    router.back()
    await vi.waitFor(() => expect(controls().props('viewMode')).toBe('board'))
    expect(router.currentRoute.value.query.search).toBeUndefined()
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'text', value: 'Alpha' })
    wrapper.unmount()
  })

  it('restores the last valid map selection per project and keeps an explicit URL authoritative', async () => {
    const first = await render('/projects/7/tasks?view=graph&task=task-a')
    expect(sessionStorage.getItem('stackos:work-map-task:7')).toBe('task-a')
    first.wrapper.unmount()
    const restored = await render('/projects/7/tasks?view=graph')
    expect(restored.controls().props('activeTaskKey')).toBe('task-a')
    expect(restored.router.currentRoute.value.query.task).toBe('task-a')
    restored.wrapper.unmount()
    const explicitValid = await render('/projects/7/tasks?view=graph&task=task-b')
    expect(explicitValid.controls().props('activeTaskKey')).toBe('task-b')
    explicitValid.wrapper.unmount()
    const explicit = await render('/projects/7/tasks?view=graph&task=missing')
    expect(explicit.wrapper.text()).toContain('Task unavailable')
    expect(explicit.router.currentRoute.value.query.task).toBe('missing')
    expect(sessionStorage.getItem('stackos:work-map-task:7')).toBe('task-b')
    explicit.wrapper.unmount()
    expect(sessionStorage.getItem('stackos:work-map-task:8')).toBeNull()
  })

  it('replaces deleted remembered tasks with the first current picker task on map entry', async () => {
    sessionStorage.setItem('stackos:work-map-task:7', 'deleted-task')
    const { wrapper, router, controls } = await render()
    expect(sessionStorage.getItem('stackos:work-map-task:7')).toBeNull()
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'graph')
    await flushPromises()
    expect(controls().props('activeTaskKey')).toBe('task-b')
    expect(router.currentRoute.value.query.task).toBe('task-b')
    expect(sessionStorage.getItem('stackos:work-map-task:7')).toBe('task-b')
    wrapper.unmount()
  })

  it('waits for a successful index and honors a newer URL selection while that request is pending', async () => {
    let resolveIndex!: (value: TrackerSnapshot) => void
    const pending = new Promise<TrackerSnapshot>(resolve => { resolveIndex = resolve })
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_index_only ? pending : read(name, args))
    const { wrapper, router, controls } = await render('/projects/7/tasks?view=graph')
    expect(router.currentRoute.value.query.task).toBeUndefined()
    expect(wrapper.text()).toContain('Loading work')
    await router.push('/projects/7/tasks?view=graph&task=task-a')
    resolveIndex(trackerSnapshot([taskA, taskB], []))
    await flushPromises()
    expect(controls().props('activeTaskKey')).toBe('task-a')
    expect(router.currentRoute.value.query.task).toBe('task-a')
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'task-a', include_graph: true }))
    expect(mocks.callOperation).not.toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'task-b' }))
    wrapper.unmount()
  })

  it('does not promote stale memory into an explicit URL when entering the map before the index arrives', async () => {
    sessionStorage.setItem('stackos:work-map-task:7', 'deleted-task')
    let resolveIndex!: (value: TrackerSnapshot) => void
    const pending = new Promise<TrackerSnapshot>(resolve => { resolveIndex = resolve })
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_index_only ? pending : read(name, args))
    const { wrapper, router, controls } = await render()
    wrapper.findComponent({ name: 'UiSegmentedControl' }).vm.$emit('select', 'graph')
    await flushPromises()
    expect(router.currentRoute.value.query.task).toBeUndefined()
    resolveIndex(trackerSnapshot([taskA, taskB], []))
    await flushPromises()
    expect(router.currentRoute.value.query.task).toBe('task-b')
    expect(controls().props('activeTaskKey')).toBe('task-b')
    expect(mocks.callOperation).not.toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'deleted-task' }))
    wrapper.unmount()
  })

  it('does not choose a task for an empty or failed index and defaults after a successful retry', async () => {
    dataMock([], [])
    const empty = await render('/projects/7/tasks?view=graph')
    expect(empty.controls().props('activeTaskKey')).toBe('')
    expect(empty.router.currentRoute.value.query.task).toBeUndefined()
    expect(empty.wrapper.text()).toContain('No tasks yet')
    expect(empty.wrapper.get('.ui-empty-state').text()).not.toContain('Select a task')
    empty.wrapper.unmount()
    mocks.callOperation.mockRejectedValue(new Error('Index unavailable'))
    const failed = await render('/projects/7/tasks?view=graph')
    expect(failed.router.currentRoute.value.query.task).toBeUndefined()
    expect(failed.wrapper.text()).toContain('Index unavailable')
    dataMock()
    await failed.wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    expect(failed.router.currentRoute.value.query.task).toBe('task-b')
    failed.wrapper.unmount()
  })

  it('keeps a valid selected task on refresh even when a newer task appears', async () => {
    const { wrapper, router, controls } = await render('/projects/7/tasks?view=graph&task=task-a')
    dataMock([trackerTask({ id: 9, key: 'task-new', created_at: '2026-10-29T01:00:00Z' }), taskA, taskB])
    await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    expect(controls().props('taskOptions')[0].value).toBe('task-new')
    expect(controls().props('activeTaskKey')).toBe('task-a')
    expect(router.currentRoute.value.query.task).toBe('task-a')
    wrapper.unmount()
  })

  it('retains graph selection across presentation changes and clears it only for a different task', async () => {
    const { wrapper, router } = await render('/projects/7/tasks?view=graph&task=task-a')
    const graph = () => wrapper.findComponent({ name: 'TrackerGraphPanel' })
    graph().vm.$emit('nodeClick', { event: new MouseEvent('click'), node: { id: 'ticket:ticket-a', data: { itemKind: 'ticket', itemKey: 'ticket-a' } } })
    await flushPromises()
    expect(graph().props('selectedTicket')?.key).toBe('ticket-a')
    await wrapper.get('[aria-label="Work view"] [role="tab"]:first-child').trigger('click')
    await flushPromises()
    await wrapper.get('[aria-label="Work view"] [role="tab"]:last-child').trigger('click')
    await flushPromises()
    expect(graph().props('selectedTicket')?.key).toBe('ticket-a')
    expect(graph().props('selectionVisible')).toBe(true)
    await router.push('/projects/7/tasks?view=graph&task=task-b')
    await flushPromises()
    expect(graph().props('selectionVisible')).toBe(false)
    wrapper.unmount()
  })

  it('keeps node selection on the map and opens only explicit Details in the existing side inspector', async () => {
    const { wrapper, router, dialog } = await render('/projects/7/tasks?view=graph&task=task-a', true)
    const map = wrapper.findComponent({ name: 'TrackerGraphPanel' })
    const selectNode = () => map.vm.$emit('nodeClick', { event: new MouseEvent('click'), node: { id: 'ticket:ticket-a', data: { itemKind: 'ticket', itemKey: 'ticket-a' } } })
    selectNode()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ view: 'graph', task: 'task-a' })
    expect(map.props('selectionVisible')).toBe(true)
    expect(map.props('selectedTicket')?.key).toBe('ticket-a')
    expect(map.props('selectedTicket')).not.toHaveProperty('definition_of_done_json')
    const fullReads = () => mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_key && args.projection !== 'ui')
    expect(fullReads()).toHaveLength(0)
    expect(dialog().props('modelValue')).toBe(false)
    map.vm.$emit('openSelectedDetail')
    await flushPromises()
    const inspector = () => wrapper.findComponent({ name: 'TrackerTicketDetailPanel' })
    expect(inspector().props('modelValue')).toBe(true)
    expect(inspector().findComponent({ name: 'InspectableDetailDrawer' }).exists()).toBe(true)
    expect(inspector().props('ticket').definition_of_done_json).toEqual(ticketA.definition_of_done_json)
    expect(fullReads()).toHaveLength(1)
    expect(mocks.callOperation.mock.calls.some(([name]) => name === 'tracker.taskActivity' || name === 'tracker.taskResults')).toBe(false)
    expect(document.body.textContent).toContain('Ticket')
    expect(router.currentRoute.value.query.ticket).toBeUndefined()
    selectNode()
    await flushPromises()
    expect(inspector().props('modelValue')).toBe(false)
    map.vm.$emit('openSelectedDetail')
    await flushPromises()
    map.vm.$emit('edgeClick', { event: new MouseEvent('click'), edge: { id: 'edge-a', target: 'ticket:ticket-a' } })
    await flushPromises()
    expect(inspector().props('modelValue')).toBe(false)
    expect(map.props('selectionLabel')).toBe('Selected relation')
    map.vm.$emit('openSelectedDetail')
    await flushPromises()
    map.vm.$emit('clearGraphFocus')
    await flushPromises()
    expect(map.props('selectionVisible')).toBe(false)
    expect(inspector().props('modelValue')).toBe(false)
    selectNode()
    await flushPromises()
    map.vm.$emit('openSelectedDetail')
    await flushPromises()
    map.vm.$emit('paneClick', new MouseEvent('click'))
    await flushPromises()
    expect(inspector().props('modelValue')).toBe(false)
    expect(map.props('selectionVisible')).toBe(false)
    selectNode()
    await flushPromises()
    map.vm.$emit('openSelectedDetail')
    await flushPromises()
    await router.push('/projects/7/tasks?view=graph&task=task-a&detail=task-b')
    await flushPromises()
    expect(dialog().props('task')?.key).toBe('task-b')
    expect(dialog().props('modelValue')).toBe(true)
    expect(inspector().props('modelValue')).toBe(false)
    expect(router.currentRoute.value.query.task).toBe('task-a')
    wrapper.unmount()
  })

  it('loads graph ticket details on demand and retries a failed full read inside the inspector', async () => {
    const fullTicket = trackerTicket({ definition_of_done_json: ['Verify the project adaptation'], expected_changes_json: ['Retain local workflow guidance'] })
    dataMock([taskA, taskB], [fullTicket, ticketB])
    const { wrapper } = await render('/projects/7/tasks?view=graph&task=task-a', true)
    try {
      const normal = mocks.callOperation.getMockImplementation()!
      let rejectRead!: (error: Error) => void
      mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_key && args.projection !== 'ui'
        ? new Promise((_resolve, reject) => { rejectRead = reject }) : normal(name, args))
      const map = wrapper.findComponent({ name: 'TrackerGraphPanel' })
      const inspector = wrapper.findComponent({ name: 'TrackerTicketDetailPanel' })
      map.vm.$emit('nodeClick', { event: new MouseEvent('click'), node: { id: 'ticket:ticket-a', data: { itemKind: 'ticket', itemKey: 'ticket-a' } } })
      map.vm.$emit('openSelectedDetail')
      await flushPromises()
      expect(inspector.props('modelValue')).toBe(true)
      expect(inspector.props('ticket')).toBeNull()
      expect(popup().text()).toContain('Loading ticket details')
      rejectRead(new Error('Ticket details temporarily unavailable'))
      await flushPromises()
      expect(popup().text()).toContain('Ticket details temporarily unavailable')
      expect(popup().text()).not.toContain('Loading ticket details')
      mocks.callOperation.mockImplementation(normal)
      await popup().findAll('button').find(button => button.text() === 'Retry')!.trigger('click')
      await flushPromises()
      expect(inspector.props('ticket')).toMatchObject(fullTicket)
      expect(popup().text()).toContain('Verify the project adaptation')
      expect(popup().text()).toContain('Retain local workflow guidance')
      expect(popup().text()).not.toContain('Ticket details temporarily unavailable')
    } finally { wrapper.unmount() }
  })

  it.each(['resolve', 'reject'])('ignores a stale graph detail %s after selecting another task', async outcome => {
    const { wrapper, router } = await render('/projects/7/tasks?view=graph&task=task-a', true)
    try {
      const normal = mocks.callOperation.getMockImplementation()!
      let resolveRead!: (value: TrackerSnapshot) => void
      let rejectRead!: (error: Error) => void
      mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.task_key === 'task-a' && args.projection !== 'ui'
        ? new Promise((resolve, reject) => { resolveRead = resolve; rejectRead = reject }) : normal(name, args))
      const selectAndOpen = (key: string) => {
        const map = wrapper.findComponent({ name: 'TrackerGraphPanel' })
        map.vm.$emit('nodeClick', { event: new MouseEvent('click'), node: { id: `ticket:${key}`, data: { itemKind: 'ticket', itemKey: key } } })
        map.vm.$emit('openSelectedDetail')
      }
      selectAndOpen('ticket-a')
      await flushPromises()
      await router.push('/projects/7/tasks?view=graph&task=task-b')
      await flushPromises()
      selectAndOpen('ticket-b')
      await flushPromises()
      const inspector = wrapper.findComponent({ name: 'TrackerTicketDetailPanel' })
      expect(inspector.props('ticket')?.key).toBe('ticket-b')
      if (outcome === 'resolve') resolveRead(trackerSnapshot([taskA], [ticketA]))
      else rejectRead(new Error('Stale task error'))
      await flushPromises()
      expect(inspector.props('ticket')?.key).toBe('ticket-b')
      expect(inspector.props('parentTask')?.key).toBe('task-b')
      expect(inspector.props('error')).toBeNull()
      expect(inspector.props('loading')).toBe(false)
      expect(popup().text()).not.toContain('Stale task error')
    } finally { wrapper.unmount() }
  })

  it('keeps one persistent frame and restores task reading position, disclosures and row focus', async () => {
    dataMock([taskA, taskB], [ticketA, ...Array.from({ length: 6 }, (_, index) => trackerTicket({
      id: 20 + index, key: `extra-${index}`, title: `Extra ticket ${index}`, task_id: 2, task_key: 'task-b',
    })), ticketB])
    const { wrapper, router } = await render('/projects/7/tasks?detail=task-b', true)
    expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
    const frame = popup().get('[role="dialog"]').element
    const body = popup().get('.ui-dialog__body').element as HTMLElement
    const more = popup().findAll('details').find(item => item.text().includes('More details'))!.element
    more.open = true
    const trace = popup().findAll('details').find(item => item.get('summary').text() === 'Trace')!.element
    trace.open = true
    const list = popup().get('[aria-label="Task tickets"]').element as HTMLElement
    list.scrollTop = 40
    await popup().get('[data-edit-content]').trigger('click')
    await popup().get('[data-description-editor]').setValue('Retained description draft')
    const editor = popup().get('[data-description-editor]').element
    body.scrollTop = 180
    const ticketButton = popup().findAll('button').find(button => button.text().includes('Beta ticket'))!
    ;(ticketButton.element as HTMLElement).focus()
    await ticketButton.trigger('click')
    await flushPromises()
    expect(popup().get('[role="dialog"]').element).toBe(frame)
    expect(body.scrollTop).toBe(0)
    expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
    expect(popup().get('[role="dialog"]').text()).toContain('Beta ticket')
    expect(popup().get('[role="dialog"]').element.contains(document.activeElement)).toBe(true)
    const back = popup().findAll('button').find(button => button.text() === 'Back to task')!
    await back.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    expect(router.currentRoute.value.query.ticket).toBeUndefined()
    expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
    expect(popup().get('[role="dialog"]').text()).toContain('Beta task')
    expect(popup().get('[role="dialog"]').element).toBe(frame)
    expect(more.isConnected).toBe(true)
    expect(more.open).toBe(true)
    expect(trace.open).toBe(true)
    expect(popup().get('[data-description-editor]').element).toBe(editor)
    expect((editor as HTMLTextAreaElement).value).toBe('Retained description draft')
    expect(list.scrollTop).toBe(40)
    expect(body.scrollTop).toBe(180)
    expect(document.activeElement).toBe(ticketButton.element)
    const native = vi.spyOn(window, 'confirm').mockReturnValue(false)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await decideDiscard('Discard changes')
    expect(native).not.toHaveBeenCalled()
    expect(popup().findAll('[role="dialog"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('resets reading state for a different task without replacing the detail frame', async () => {
    const { wrapper, router } = await render('/projects/7/tasks?detail=task-b', true)
    const frame = popup().get('[role="dialog"]').element
    const body = popup().get('.ui-dialog__body').element as HTMLElement
    popup().findAll('details').find(item => item.get('summary').text() === 'More details')!.element.open = true
    body.scrollTop = 150
    await router.push({ query: { detail: 'task-a' } })
    await flushPromises()
    expect(popup().get('[role="dialog"]').element).toBe(frame)
    expect(popup().get('h2').text()).toBe('Alpha task')
    expect(popup().findAll('details').every(item => !item.element.open)).toBe(true)
    expect(body.scrollTop).toBe(0)
    wrapper.unmount()
  })

  it('labels ticket count links explicitly while grouping by each task’s own status', async () => {
    const { wrapper, board, controls } = await render('/projects/7/tasks?work_entry=tickets:complete')
    expect(controls().props('boardFilters').clauses).toContainEqual({ field: 'ticket-status', value: 'complete' })
    expect(board().props('rows').map((row: {key: string}) => row.key)).toEqual(['task-b'])
    wrapper.unmount()
  })

  it('never silently substitutes another task for an unavailable map or detail identity', async () => {
    const { wrapper, router, dialog } = await render('/projects/7/tasks?view=graph&task=missing')
    expect(wrapper.text()).toContain('Task unavailable')
    expect(router.currentRoute.value.query.task).toBe('missing')
    await router.push('/projects/7/tasks?detail=missing')
    await flushPromises()
    expect(dialog().props('task')).toBeNull()
    expect(dialog().props('error')).toContain('no longer available')
    expect(mocks.callOperation).not.toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'task-a' }))
    wrapper.unmount()
  })

  it('keeps unavailable ticket URLs explicit in the same bounded frame', async () => {
    const { wrapper, router } = await render('/projects/7/tasks?detail=task-b&ticket=missing', true)
    const frame = popup().get('[role="dialog"]').element
    expect(popup().text()).toContain('This ticket is no longer available')
    expect(popup().findAll('button').some(button => button.text() === 'Back to task')).toBe(true)
    await router.push('/projects/7/tasks?ticket=missing')
    await flushPromises()
    expect(popup().get('[role="dialog"]').element).toBe(frame)
    expect(popup().text()).toContain('This ticket is no longer available')
    expect(popup().findAll('button').some(button => button.text() === 'Back to task')).toBe(false)
    wrapper.unmount()
  })

  it('ignores stale detail responses after another task is opened', async () => {
    let resolveA!: (value: TrackerSnapshot) => void
    const pendingA = new Promise<TrackerSnapshot>(resolve => { resolveA = resolve })
    const defaultMock = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name: string, args: Record<string, unknown>) => name === 'tracker.get' && args.task_key === 'task-a' ? pendingA : defaultMock(name, args))
    const { wrapper, router, dialog } = await render('/projects/7/tasks', true)
    await router.push('/projects/7/tasks?detail=task-a')
    await flushPromises()
    expect(dialog().props('loading')).toBe(true)
    await router.push('/projects/7/tasks?detail=task-b')
    await flushPromises()
    expect(dialog().props('task')?.key).toBe('task-b')
    await popup().get('textarea').setValue('Draft belongs to Beta')
    resolveA(trackerSnapshot([taskA], [ticketA]))
    await flushPromises()
    expect(dialog().props('task')?.key).toBe('task-b')
    expect(popup().get('textarea').element.value).toBe('Draft belongs to Beta')
    wrapper.unmount()
  })

  it.each(['open', 'content-refresh'] as const)('preserves newer accepted UI metrics through a late %s detail response', async path => {
    const metric = (total: number) => ({ ...agentStatsFixture().totals, reported_usage: { ...agentStatsFixture().totals.reported_usage, total } })
    dataMock([{ ...taskA, agent_stats: metric(10) }], [], true)
    const normal = mocks.callOperation.getMockImplementation()!
    let finish: ((snapshot: TrackerSnapshot) => void) | undefined
    let pending = path === 'open'
    let fresh = false
    mocks.callOperation.mockImplementation(async (name, args) => {
      if (name === 'tracker.get' && args.task_key && !args.include_graph && pending) return new Promise<TrackerSnapshot>(done => { finish = done })
      const result = await normal(name, args)
      if (name !== 'tracker.get' || args.task_key) return result
      const demand = args.metric_demand as { task_keys: string[]; ticket_keys: string[] }
      return { ...result, projection: 'ui', metric_demand: demand,
        tasks: result.tasks.map((task: TrackerTask) => ({ ...task, agent_stats: demand.task_keys.includes(task.key) ? metric(fresh ? 20 : 10) : null,
          active_execution: fresh ? null : task.active_execution, work_duration: fresh ? null : task.work_duration })) }
    })
    const { wrapper, router, board, dialog } = await render()
    try {
      const stream = mocks.stream.mock.lastCall![0]
      const frame = () => stream.onUsage({ projection: 'ui', scope_complete: true, scope: 'project', project_id: 7,
        projects: [{ project_id: 7, rev: 1, metric_demand: { task_keys: [], ticket_keys: [] } }], tasks: [], tickets: [], replace: true })
      frame()
      await router.push('/projects/7/tasks?detail=task-a')
      await flushPromises()
      let refresh: Promise<TrackerTask> | undefined
      if (path === 'content-refresh') {
        pending = true
        refresh = dialog().props('refreshContent')('task-a')
        await flushPromises()
      }
      expect(finish).toBeTypeOf('function')
      fresh = true
      frame()
      await vi.waitFor(() => expect(board().props('rows')[0].task.agent_stats?.reported_usage.total).toBe(20))
      finish!(trackerSnapshot([{ ...taskA, description: 'Full primary content', agent_stats: metric(10) }], []))
      await refresh
      await flushPromises()
      expect(dialog().props('task')).toMatchObject({ description: 'Full primary content', active_execution: null, work_duration: null })
      expect(dialog().props('task').agent_stats.reported_usage.total).toBe(20)
      expect(board().props('rows')[0].task.agent_stats.reported_usage.total).toBe(20)
    } finally { wrapper.unmount() }
  })

  it('refreshes the board for project events without a selected task', async () => {
    const { wrapper, board } = await render()
    const onEvent = mocks.stream.mock.calls.at(-1)![0].onEvent
    dataMock([{ ...taskA, status: 'complete', completed_at: '2026-11-10T11:00:00Z' }, taskB], [ticketA, ticketB])
    onEvent({ id: 9301, event_type: 'tracker.task.status_changed', metadata_json: { task_key: 'task-a' } })
    await flushPromises()
    expect(board().props('rows').find((row: {key: string}) => row.key === 'task-a').task.status).toBe('complete')
    expect(mocks.stream).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each(['initial', 'navigation'])('does not reopen a stream after unmount with a pending %s map load', async (entry) => {
    let resolveGraph!: (value: TrackerSnapshot) => void
    const pending = new Promise<TrackerSnapshot>(resolve => { resolveGraph = resolve })
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.include_graph
      ? pending : read(name, args))
    const { wrapper, router } = await render(entry === 'initial'
      ? '/projects/7/tasks?view=graph&task=task-a&detail=task-b' : '/projects/7/tasks')
    if (entry === 'navigation') {
      await router.push('/projects/7/tasks?view=graph&task=task-a&detail=task-b')
      await flushPromises()
    }
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({ task_key: 'task-a', include_graph: true }))
    wrapper.unmount()
    const streamCount = mocks.stream.mock.calls.length
    const requestCount = mocks.callOperation.mock.calls.length
    resolveGraph(trackerSnapshot([taskA], [ticketA], true))
    await flushPromises()
    expect(mocks.stream).toHaveBeenCalledTimes(streamCount)
    expect(mocks.callOperation).toHaveBeenCalledTimes(requestCount)
  })

  it('keeps only the new project stream when the previous project map response arrives late', async () => {
    let resolveGraph!: (value: TrackerSnapshot) => void
    const pending = new Promise<TrackerSnapshot>(resolve => { resolveGraph = resolve })
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.get' && args.include_graph
      ? pending : read(name, args))
    const { wrapper, router, board } = await render('/projects/7/tasks')
    await router.push('/projects/7/tasks?view=graph&task=task-a')
    await flushPromises()
    await router.push('/projects/8/tasks')
    await flushPromises()
    expect(mocks.stream).toHaveBeenLastCalledWith(expect.objectContaining({ projectId: 8, taskKey: undefined }))
    const streamCount = mocks.stream.mock.calls.length
    const requestCount = mocks.callOperation.mock.calls.length
    resolveGraph(trackerSnapshot([{ ...taskA, title: 'Stale old-project task' }], [ticketA], true))
    await flushPromises()
    expect(mocks.stream).toHaveBeenCalledTimes(streamCount)
    expect(mocks.callOperation).toHaveBeenCalledTimes(requestCount)
    expect(board().props('rows').map((row: { task: TrackerTask }) => row.task.title)).not.toContain('Stale old-project task')
    wrapper.unmount()
  })

  it.each(['board', 'graph'] as const)('saves popup content and refreshes only current %s metric demand', async view => {
    const saved = { ...taskB, description: 'Updated description', updated_at: 'revision-2',
      context_json: { operator_inputs: [{ id: 'input-1', text: 'Please check the edge case.', created_at: '2026-10-28T12:00:00Z', actor: 'local-user:operator' }] },
    }
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      if (name !== 'tracker.updateTaskContent') return read(name, args)
      dataMock([taskA, saved])
      return { data: { task: { ...saved, description: 'Older receipt description', ticket_summary: null }, replayed: true } }
    })
    const { wrapper, board } = await render(`/projects/7/tasks?detail=task-b${view === 'graph' ? '&view=graph&task=task-a' : ''}`, true)
    if (view === 'board') {
      board().vm.$emit('metricDemand', ['task-a'])
      await vi.waitFor(() => expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', expect.objectContaining({
        metric_demand: { task_keys: ['task-b', 'task-a'], ticket_keys: [] },
      }), expect.anything()))
    }
    await flushPromises()
    mocks.callOperation.mockClear()
    const button = (text: string) => popup().findAll('button').find(item => item.text() === text)!
    await button('Edit description').trigger('click')
    const fields = popup().findAll('textarea')
    await fields[0]!.setValue('Updated description')
    await fields[1]!.setValue('Please check the edge case.')
    await button('Save description and input').trigger('click')
    await flushPromises()
    expect(mocks.callOperation).toHaveBeenCalledWith('tracker.updateTaskContent', expect.objectContaining({
      task_key: 'task-b', project_id: 7, description: 'Updated description', additional_input: 'Please check the edge case.',
      expected_updated_at: taskB.updated_at, idempotency_key: expect.any(String),
    }))
    expect(popup().text()).toContain('Updated description')
    expect(popup().text()).not.toContain('Older receipt description')
    expect(popup().get('[aria-label="Additional input history"]').text()).toContain('Please check the edge case.')
    expect(popup().get('textarea').element.value).toBe('')
    expect(board().props('rows').find((row: { key: string }) => row.key === 'task-b').completedCount).toBe(1)
    expect(board().props('rows').find((row: { key: string }) => row.key === 'task-b').totalCount).toBe(1)
    expect(popup().text()).toContain('Changes saved.')
    const indexes = mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only)
    expect(indexes.length).toBeGreaterThan(0)
    for (const [, args] of indexes) expect(args).toMatchObject({ projection: 'ui', metric_demand: {
      task_keys: view === 'board' ? ['task-b', 'task-a'] : ['task-b'], ticket_keys: [],
    } })
    const currentRead = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args, options) => name === 'tracker.updateTaskContent'
      ? Promise.reject(new ApiError('conflict', 409, {})) : currentRead(name, args, options))
    await button('Edit description').trigger('click')
    await popup().findAll('textarea')[0]!.setValue('Draft after another edit')
    await button('Save description').trigger('click')
    await flushPromises()
    mocks.callOperation.mockClear()
    await button('Load latest content').trigger('click')
    await flushPromises()
    const latestIndexes = mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only)
    expect(latestIndexes).toHaveLength(1)
    expect(latestIndexes[0]![1]).toMatchObject({ projection: 'ui', metric_demand: {
      task_keys: view === 'board' ? ['task-b', 'task-a'] : ['task-b'], ticket_keys: [],
    } })
    wrapper.unmount()
  })

  it('protects the same draft on close, history, ticket inspection, dependencies and leaving Work', async () => {
    const { wrapper, router, board, dialog } = await render('/projects/7/tasks', true)
    board().vm.$emit('openTask', 'task-b')
    await flushPromises()
    await popup().get('textarea').setValue('Keep my unsaved input')
    const readsBeforeAbortedNavigation = mocks.callOperation.mock.calls.length
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    dialog().vm.$emit('update:modelValue', false)
    await decideDiscard('Keep editing')
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    router.back()
    await decideDiscard('Keep editing')
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    dialog().vm.$emit('openTicket', ticketB)
    await flushPromises()
    expect(router.currentRoute.value.query.ticket).toBe('ticket-b')
    expect(confirm).not.toHaveBeenCalled()
    await router.push({ query: { detail: 'task-b' } })
    await flushPromises()
    expect(popup().get('textarea').element.value).toBe('Keep my unsaved input')
    dialog().vm.$emit('viewDependencies', 'task-b')
    await decideDiscard('Keep editing')
    expect(router.currentRoute.value.query.view).toBeUndefined()
    const leaving = router.push('/other')
    await decideDiscard('Keep editing')
    await leaving
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    expect(popup().get('textarea').element.value).toBe('Keep my unsaved input')
    expect(mocks.callOperation).toHaveBeenCalledTimes(readsBeforeAbortedNavigation)
    expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
    dialog().vm.$emit('viewDependencies', 'task-b')
    await decideDiscard('Discard changes')
    expect(confirm).not.toHaveBeenCalled()
    expect(router.currentRoute.value.query).toMatchObject({ view: 'graph', task: 'task-b' })
    expect(router.currentRoute.value.query.detail).toBeUndefined()
    wrapper.unmount()
  })

  it('blocks close and history during an in-flight content save and permits them once refreshed', async () => {
    let resolve!: (value: unknown) => void
    const read = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation((name, args) => name === 'tracker.updateTaskContent'
      ? new Promise(done => { resolve = done }) : read(name, args))
    const { wrapper, router, board, dialog } = await render('/projects/7/tasks', true)
    board().vm.$emit('openTask', 'task-b')
    await flushPromises()
    await popup().get('textarea').setValue('Saving input')
    const save = popup().findAll('button').find(item => item.text() === 'Add input')!
    await save.trigger('click')
    await flushPromises()
    expect(popup().get('textarea').attributes('readonly')).toBeDefined()
    dialog().vm.$emit('update:modelValue', false)
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    expect(popup().text()).toContain('Please wait for the current request')
    resolve({ data: { task: taskB, replayed: false } })
    await flushPromises()
    dialog().vm.$emit('update:modelValue', false)
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBeUndefined()
    wrapper.unmount()
  })
})

function trackerTask(overrides: Partial<TrackerTask> = {}): TrackerTask {
  return {
    board_column: overrides.status === 'complete' ? 'done' : overrides.status === 'deferred' ? 'backlog' : overrides.status === 'not-started' ? 'todo' : overrides.status ?? 'in-progress',
    id: 1,
    project_id: 7,
    tracker_id: 1,
    key: 'task-a',
    title: 'Task',
    goal: '',
    description: '',
    status: 'in-progress',
    priority_key: 'normal',
    lane_key: 'in-progress',
    owner: null,
    task_type: 'delivery',
    order_index: 0,
    source_kind: 'manual',
    source_json: null,
    definition_of_done_json: [],
    constraints_json: [],
    expected_outcomes_json: [],
    completion_evidence_json: null,
    context_json: null,
    metadata_json: null,
    created_by: 'codex',
    created_at: '2026-07-10T00:00:00Z',
    updated_at: '2026-07-10T00:00:00Z',
    started_at: '2026-07-10T00:00:00Z',
    completed_at: null,
    ...overrides,
  }
}

function trackerTicket(overrides: Partial<TrackerTicket> = {}): TrackerTicket {
  return {
    id: 11,
    project_id: 7,
    tracker_id: 1,
    task_id: 1,
    task_key: 'task-a',
    parent_ticket_id: null,
    parent_ticket_key: null,
    run_plan_id: null,
    run_plan_step_id: null,
    run_id: null,
    agent_request_id: null,
    key: 'ticket-a',
    title: 'Ticket',
    goal: '',
    status: 'in-progress',
    kind: 'ticket',
    assignee: null,
    priority_key: 'normal',
    lane_key: 'in-progress',
    order_index: 0,
    blocker_reason: null,
    outcome: null,
    effort: null,
    source_kind: 'manual',
    source_json: null,
    definition_of_done_json: [],
    constraints_json: [],
    expected_changes_json: [],
    allowed_paths_json: [],
    completion_evidence_json: null,
    context_json: null,
    metadata_json: null,
    created_by: 'codex',
    claimed_at: null,
    created_at: '2026-07-10T00:00:00Z',
    updated_at: '2026-07-10T00:00:00Z',
    started_at: '2026-07-10T00:00:00Z',
    completed_at: null,
    dependency_keys: [],
    blocked_by: [],
    reference_count: 0,
    link_count: 0,
    ...overrides,
  }
}

function trackerSnapshot(
  tasks: TrackerTask[],
  tickets: TrackerTicket[],
  includeGraph = false,
): TrackerSnapshot {
  return {
    tracker: {
      id: 1,
      project_id: 7,
      key: 'project',
      name: 'Project tracker',
      description: '',
      rev: 1,
      created_at: '2026-07-10T00:00:00Z',
      updated_at: '2026-07-10T00:00:00Z',
    },
    lanes: [],
    priorities: [],
    tasks,
    tickets,
    dependencies: [],
    links: [],
    graph: includeGraph ? { nodes: [], edges: [], warnings: [], layout_hints: {} } : null,
  }
}
