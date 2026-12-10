import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { TaskDeliveryStateOutStatus } from '@/api'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { agentStatsFixture } from './home/agentStatsFixtures'
import TaskTrackerView from './TaskTrackerView.vue'
import { ApiError } from '@/lib/client'
import { defaultBoardFilters, saveBoardFilters } from './task-tracker/boardFilters'
import dagre from '@dagrejs/dagre'
import { defineComponent, inject } from 'vue'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { subscribeUsageUpdates } from '@/lib/usageUpdates'
import { useAuthStore } from '@/stores/auth'
import { useStackOsResourcesStore } from '@/stores/stackosResources'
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
    if (operation === 'localRuntime.list') return { items: [] }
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

async function render(url = '/projects/7/tasks', realDialogs = false, realControls = false, realBoard = false, realCapacity = false, readOnlyBoard = false, catalogueMode = false) {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects/:id/tasks', component: TaskTrackerView, props: { readOnlyBoard, catalogueMode } },
    { path: '/other', component: { template: '<div>Other page</div>' } },
  ] })
  await router.push(url)
  await router.isReady()
  const pinia = createPinia()
  if (readOnlyBoard || catalogueMode) {
    const auth = useAuthStore(pinia)
    auth.mode = 'server'; auth.clientMode = 'desktop-catalogue'; auth.csrfToken = 'csrf-a'; auth.state = { kind: 'ready' }
  }
  const wrapper = mount({ template: '<RouterView :key="$route.params.id" />' }, {
    attachTo: realDialogs || realBoard ? document.body : undefined,
    global: { plugins: [router, pinia], stubs: {
      ProjectPageHeader: { template: '<header><slot name="actions" /></header>' },
      DeliveryCapacityControl: realCapacity ? false : { name: 'DeliveryCapacityControl', props: ['projectId'], template: '<div data-test="queue-control" />' },
      TaskTrackerCommandPanel: realControls ? false : { name: 'TaskTrackerCommandPanel', props: ['viewMode','activeTaskKey','taskOptions','search','filtersActive','boardFilters','taskAgentStats','taskAutomated','taskDelivery','abortTarget'], template: '<nav />' },
      TrackerBoardPanel: realBoard ? false : { name: 'TrackerBoardPanel', components: { FeedProbe }, props: ['rows','hideEmptyColumns','editPending','editPendingColumns','editError'], template: '<section data-test="board"><FeedProbe /><button v-for="row in rows" :key="row.key" @click="$emit(\'openTask\', row.key)">{{ row.task.title }}</button></section>' },
      TrackerGraphPanel: { name: 'TrackerGraphPanel', components: { FeedProbe }, props: ['loading','activeTaskTitle','selectedTicket','selectionVisible','selectionLabel','flow'], template: '<section data-test="graph"><FeedProbe /></section>' },
      TrackerWarningSummary: true,
      TrackerTaskDetailDialog: realDialogs ? false : { name: 'TrackerTaskDetailDialog', props: ['modelValue','task','tickets','loading','error','contexts','ticket','ticketKey','results','activity','refreshContent'], template: '<aside />' },
      TrackerTicketDetailPanel: realDialogs ? false : { name: 'TrackerTicketDetailPanel', props: ['modelValue','ticket','parentTask','loading','error','presentation'], template: '<aside />' },
    }},
  })
  await flushPromises()
  return { wrapper, router, controls: () => wrapper.findComponent({ name: 'TaskTrackerCommandPanel' }), board: () => wrapper.findComponent({ name: 'TrackerBoardPanel' }), dialog: () => wrapper.findComponent({ name: 'TrackerTaskDetailDialog' }) }
}

const popup = () => new DOMWrapper(document.body)

describe('Work board navigation', () => {
  describe.each([true, false])('programmatic inspector events with readOnlyBoard=%s', readOnlyBoard => {
    it.each([
      ['moreResults', 'tracker.taskResults'],
      ['retryResults', 'tracker.taskResults'],
      ['moreHistory', 'tracker.taskActivity'],
      ['retryHistory', 'tracker.taskActivity'],
    ])('respects the reader boundary for %s', async (event, operation) => {
      const normal = mocks.callOperation.getMockImplementation()!
      mocks.callOperation.mockImplementation(async (name, args) => {
        const page = await normal(name, args)
        return name === operation ? { ...page, next_cursor: args.cursor ? null : 'next-page' } : page
      })
      const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a', true, false, false, false, readOnlyBoard)
      try {
        expect(dialog().props('task').key).toBe('task-a')
        expect(dialog().props('readOnly')).toBe(readOnlyBoard)
        mocks.callOperation.mockClear()
        dialog().vm.$emit(event)
        await flushPromises()
        expect(mocks.callOperation.mock.calls.map(([name]) => name)).toEqual(readOnlyBoard ? [] : [operation])
        if (!readOnlyBoard) expect(mocks.callOperation.mock.lastCall?.[1]).toMatchObject({
          project_id: 7, task_key: 'task-a', cursor: event.startsWith('more') ? 'next-page' : null,
        })
      } finally { wrapper.unmount() }
    })
    it('respects the reader boundary for inspectResult', async () => {
      const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a', true, false, false, false, readOnlyBoard)
      const refresh = vi.spyOn(useStackOsResourcesStore(), 'refreshSchemas').mockResolvedValue(undefined)
      try {
        expect(dialog().props('task').key).toBe('task-a')
        dialog().vm.$emit('inspectResult', { source_kind: 'resource_record' })
        await flushPromises()
        if (readOnlyBoard) expect(refresh).not.toHaveBeenCalled()
        else {
          expect(refresh).toHaveBeenCalledTimes(1)
          expect(refresh).toHaveBeenCalledWith(7)
        }
      } finally { refresh.mockRestore(); wrapper.unmount() }
    })
  })
  it.each(['success', 'error'])('retires read-only reads on task switch and close, including late %s', async outcome => {
    const normal = mocks.callOperation.getMockImplementation()!
    const pending: Array<{ resolve: (value: TrackerSnapshot) => void; reject: (error: Error) => void }> = []
    mocks.callOperation.mockImplementation((name, args) => args.task_key
      ? new Promise((resolve, reject) => pending.push({ resolve, reject })) : normal(name, args))
    const { wrapper, router, dialog } = await render('/projects/7/tasks?detail=task-a', false, false, false, false, true)
    try {
      expect(pending).toHaveLength(1)
      await router.push('/projects/7/tasks?detail=task-b'); await flushPromises()
      expect(pending).toHaveLength(2)
      pending[1]!.resolve(projected(trackerSnapshot([taskB], [ticketB]), 'ui'))
      await flushPromises()
      expect(dialog().props('task').key).toBe('task-b')
      if (outcome === 'success') pending[0]!.resolve(projected(trackerSnapshot([taskA], [ticketA]), 'ui'))
      else pending[0]!.reject(new ApiError('Retired private failure', 403, {}))
      await flushPromises()
      expect(dialog().props('task').key).toBe('task-b')
      expect(dialog().props('error')).toBeNull()
      await router.push('/projects/7/tasks?detail=task-a'); await flushPromises()
      await router.push('/projects/7/tasks'); await flushPromises()
      await router.push('/projects/7/tasks?detail=task-a'); await flushPromises()
      expect(pending).toHaveLength(4)
      pending[2]!.resolve(projected(trackerSnapshot([taskA], [ticketA]), 'ui'))
      await flushPromises()
      expect(dialog().props('task')).toBeNull()
      pending[3]!.resolve(projected(trackerSnapshot([taskA], [ticketA]), 'ui'))
      await flushPromises()
      expect(dialog().props('task').key).toBe('task-a')
    } finally { wrapper.unmount() }
  })
  it('marks retained read-only content stale on transport failure and clears it on refusal', async () => {
    const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a', false, false, false, false, true)
    try {
      expect(dialog().props('task').key).toBe('task-a')
      mocks.callOperation.mockRejectedValue(new ApiError('Private upstream failure', 503, {}))
      dialog().vm.$emit('retry'); await flushPromises()
      expect(dialog().props('task').key).toBe('task-a')
      expect(dialog().props('error')).toContain('stale')
      mocks.callOperation.mockRejectedValue(new ApiError('Private missing target', 404, {}))
      dialog().vm.$emit('retry'); await flushPromises()
      expect(dialog().props('task')).toBeNull()
      expect(dialog().props('error')).not.toContain('stale')
      dataMock([{ ...taskA, description: 'Recovered task' }], [ticketA])
      dialog().vm.$emit('retry'); await flushPromises()
      expect(dialog().props('task').description).toBe('Recovered task')
    } finally { wrapper.unmount() }
  })
  it.each(['tracker', 'task', 'ticket', 'missing'])('rejects a mismatched read-only %s response', async mismatch => {
    const normal = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args) => {
      const next = await normal(name, args)
      if (!args.task_key) return next
      if (mismatch === 'tracker') next.tracker.project_id = 99
      if (mismatch === 'task') next.tasks[0].project_id = 99
      if (mismatch === 'ticket') next.tickets[0].task_id = 99
      if (mismatch === 'missing') next.tasks = []
      return next
    })
    const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a', false, false, false, false, true)
    try {
      expect(dialog().props('task')).toBeNull()
      expect(dialog().props('error')).toContain('unavailable')
    } finally { wrapper.unmount() }
  })
  it('opens and refreshes only the selected read-only task through a fresh UI read', async () => {
    const { wrapper, router } = await render('/projects/7/tasks', true, true, true, true, true)
    try {
      await wrapper.get('[aria-label="Inspect task #1: Alpha task"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ detail: 'task-a' })
      expect(popup().text()).toContain(taskA.goal)
      expect(popup().text()).toContain(taskA.description)
      expect(popup().text()).toContain(ticketA.title)
      expect(popup().find('[data-edit-content]').exists()).toBe(false)
      expect(popup().text()).not.toContain('More details')
      expect(popup().text()).not.toContain('View graph')
      const reads = () => mocks.callOperation.mock.calls.filter(([, args]) => args.task_key)
      expect(reads()).toHaveLength(1)
      expect(reads()[0]![1]).toEqual({ project_id: 7, task_key: 'task-a', task_index_only: false,
        projection: 'ui', include_graph: false, metric_demand: { task_keys: [], ticket_keys: [] } })
      dataMock([{ ...taskA, description: 'Fresh server description' }, taskB])
      await popup().findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
      await flushPromises()
      expect(popup().text()).toContain('Fresh server description')
      expect(reads()).toHaveLength(2)
      expect(mocks.callOperation.mock.calls.every(([name]) => name === 'tracker.get')).toBe(true)
      expect(mocks.stream).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })
  it('keeps the read-only index authoritative across a retained numeric-project usage channel', async () => {
    const unsubscribe = subscribeUsageUpdates(7, { usage: () => {} })
    const stream = mocks.stream.mock.lastCall![0]
    let resolve!: (value: TrackerSnapshot) => void
    mocks.callOperation.mockImplementation(() => new Promise<TrackerSnapshot>(done => { resolve = done }))
    const { wrapper, board } = await render('/projects/7/tasks?view=graph&task=private&detail=private', false, true, true, true, true)
    try {
      expect(mocks.stream).toHaveBeenCalledTimes(1)
      const authoritative = { ...taskA, agent_stats: null, active_execution: null, work_duration: null }
      stream.onUsage({ tasks: [{ ...authoritative, agent_stats: agentStatsFixture().totals,
        active_execution: { invocation_id: 'foreign-channel' }, work_duration: { total_seconds: 999 } }], tickets: [] })
      resolve(projected(trackerSnapshot([authoritative], []), 'ui'))
      await flushPromises()
      expect(board().props('rows')[0].task).toMatchObject({ agent_stats: null, active_execution: null, work_duration: null })
      expect(wrapper.find('[data-test="queue-control"]').exists()).toBe(false)
      expect(wrapper.find('[aria-label^="Open graph"]').exists()).toBe(false)
      expect(wrapper.find('[data-reorder-handle]').exists()).toBe(false)
      expect(mocks.callOperation.mock.calls.every(([name, args]) => name === 'tracker.get' && args.task_index_only && !args.include_graph && args.metric_demand.ticket_keys.length === 0)).toBe(true)
    } finally { wrapper.unmount(); unsubscribe() }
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
      const execution = agent ? { live_usage: null, connection_state: null, stop_requested: false, invocation_id: `call-${index}`, agent, model, host_key: 'codex', started_at: `2026-11-08T01:0${index}:00Z`, ticket_key: ticketA.key } : null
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
    const delivery = { status: TaskDeliveryStateOutStatus.stopped, ticketKey: ticketA.key, reason: 'Browser access denied.', stop_context: null, needs_attention: false, stop_unconfirmed: false }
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
    const automaticTask = { ...taskA, agent_stats: alpha, delivery: { status: TaskDeliveryStateOutStatus.running, ticketKey: null, reason: null, stop_context: null, needs_attention: false, stop_unconfirmed: false } }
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
    graph().vm.$emit('toggle-status', 'complete')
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
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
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
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    router.back()
    await vi.waitFor(() => expect(confirm).toHaveBeenCalledTimes(2))
    await flushPromises()
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    dialog().vm.$emit('openTicket', ticketB)
    await flushPromises()
    expect(router.currentRoute.value.query.ticket).toBe('ticket-b')
    expect(confirm).toHaveBeenCalledTimes(2)
    await router.push({ query: { detail: 'task-b' } })
    await flushPromises()
    expect(popup().get('textarea').element.value).toBe('Keep my unsaved input')
    dialog().vm.$emit('viewDependencies', 'task-b')
    await flushPromises()
    expect(router.currentRoute.value.query.view).toBeUndefined()
    await router.push('/other')
    expect(router.currentRoute.value.query.detail).toBe('task-b')
    expect(popup().get('textarea').element.value).toBe('Keep my unsaved input')
    expect(mocks.callOperation).toHaveBeenCalledTimes(readsBeforeAbortedNavigation)
    expect(popup().findAll('[role="dialog"]')).toHaveLength(1)
    confirm.mockReturnValue(true)
    dialog().vm.$emit('viewDependencies', 'task-b')
    await flushPromises()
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

  it('supports interactive catalogueMode Work with full task/ticket/results/history/H2 edits while keeping standalone plumbing disabled', async () => {
    const normal = mocks.callOperation.getMockImplementation()!
    const artifactResult = {
      source_kind: 'artifact',
      source_id: 44,
      data: {
        id: 44,
        project_id: 7,
        name: 'Build report',
        kind: 'document',
        status: 'active',
        uri: 'stackos://artifact/44',
        created_at: '2026-12-01T00:00:00Z',
      },
    }
    const resourceResult = {
      source_kind: 'resource_record',
      source_id: 45,
      occurred_at: '2026-12-01T00:00:00Z',
      associations: [],
      data: {
        id: 45,
        project_id: 7,
        resource_id: 8,
        resource_key: 'evidence',
        plugin_slug: 'engineering',
        title: 'Recorded note',
        data_json: { summary: 'Saved server evidence' },
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
        external_id: null,
        provenance_json: null,
      },
    }
    const taskWithDesc = trackerTask({
      key: 'task-a',
      title: 'Alpha task',
      description: 'Initial server description',
      priority_key: 'p2',
      status: 'not-started',
      board_column: 'todo',
    })
    dataMock([taskWithDesc, taskB], [ticketA, ticketB])
    const baseImpl = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args, options) => {
      if (name === 'tracker.taskResults') {
        return {
          project_id: 7,
          task_key: args.task_key,
          items: [artifactResult, resourceResult],
          next_cursor: null,
          warnings: [],
          coverage: 'Explicit links only',
        }
      }
      if (name === 'tracker.updateTaskPriority') {
        return { data: { rev: 2, task: { ...taskWithDesc, priority_key: args.priority_key }, changed: true, replayed: false, idempotency_key: args.idempotency_key, request_sha256: 'hash' }, project_id: 7, run_id: null }
      }
      if (name === 'tracker.updateTaskContent') {
        taskWithDesc.description = args.description ?? taskWithDesc.description
        taskWithDesc.updated_at = '2026-12-02T00:00:00Z'
        return { data: { task: taskWithDesc, rev: 2, input: null, idempotency_key: args.idempotency_key, request_sha256: 'hash', replayed: false }, project_id: 7, run_id: null }
      }
      return baseImpl(name, args, options)
    })
    localStorage.setItem('stackos:work-board-filters:7', 'keep-standalone-filters')
    sessionStorage.setItem('stackos:work-map-task:7', 'keep-standalone-map')
    const { wrapper, router, board } = await render('/projects/7/tasks', true, true, true, true, false, true)
    const refreshSchemas = vi.spyOn(useStackOsResourcesStore(), 'refreshSchemas').mockResolvedValue(undefined)
    try {
      expect(mocks.stream).not.toHaveBeenCalled()
      expect(wrapper.find('[data-test="queue-control"]').exists()).toBe(false)
      expect(wrapper.findComponent({ name: 'UiSegmentedControl' }).exists()).toBe(false)
      expect(wrapper.find('[aria-label^="Open graph"]').exists()).toBe(false)
      expect(board().find('[data-reorder-handle]').exists()).toBe(true)

      // Priority edit via useTaskBoardEdits
      await board().get('[data-task-key="task-a"] .tracker-board__priority').trigger('click')
      await board().findAll('[role="menuitem"]').find(item => item.text() === 'P0')!.trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.updateTaskPriority',
        expect.objectContaining({ project_id: 7, task_key: 'task-a', priority_key: 'p0' }),
        expect.anything(),
      )

      // Card click emits openTask (not openGraph) and loads full focused task
      await board().get('[aria-label="Inspect task #1: Alpha task"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ detail: 'task-a' })
      expect(mocks.callOperation).toHaveBeenCalledWith('tracker.get', {
        project_id: 7,
        task_key: 'task-a',
        projection: 'full',
        task_index_only: false,
        include_graph: false,
      })
      expect(popup().text()).toContain('Initial server description')
      expect(popup().text()).not.toContain('View graph')
      expect(popup().text()).not.toContain('Task context')

      // Opening resource_record result does NOT call resultResources.refreshSchemas (GET /api/v1/resources)
      await popup().get('[data-result-source="resource_record:45"]').trigger('click')
      await flushPromises()
      expect(refreshSchemas).not.toHaveBeenCalled()
      expect(popup().text()).toContain('Saved server evidence')
      await popup().findAll('button').find(button => button.text() === 'Back to task')!.trigger('click')
      await flushPromises()

      // Opening artifact result renders ArtifactRenderer
      await popup().get('[data-result-source="artifact:44"]').trigger('click')
      await flushPromises()
      expect(popup().text()).toContain('Build report')
      await popup().findAll('button').find(button => button.text() === 'Back to task')!.trigger('click')
      await flushPromises()

      // H2 description edit
      await popup().get('[data-edit-content]').trigger('click')
      await popup().get('[data-description-editor]').setValue('Updated server description')
      await popup().findAll('.ui-dialog__footer button').find(button => button.text() === 'Save description')!.trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.updateTaskContent',
        expect.objectContaining({ project_id: 7, task_key: 'task-a', description: 'Updated server description' }),
      )

      // Ticket drilldown (?detail=task-a&ticket=ticket-a) and index refresh still keeps ticket_keys: []
      await popup().get('[aria-label="Task tickets"] button').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ detail: 'task-a', ticket: 'ticket-a' })
      expect(popup().text()).toContain('Ticket')
      await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
      await flushPromises()

      const indexCalls = mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only)
      expect(indexCalls.length).toBeGreaterThan(0)
      for (const [, args] of indexCalls) {
        expect(args.metric_demand.ticket_keys).toEqual([])
        expect(args.include_graph).toBe(false)
      }
      expect(mocks.callOperation.mock.calls.some(([name]) => name === 'executionContext.list')).toBe(false)
      expect(localStorage.getItem('stackos:work-board-filters:7')).toBe('keep-standalone-filters')
      expect(sessionStorage.getItem('stackos:work-map-task:7')).toBe('keep-standalone-map')
      expect(normal).toBeTypeOf('function')
    } finally {
      refreshSchemas.mockRestore()
      wrapper.unmount()
      localStorage.clear()
      sessionStorage.clear()
    }
  })

  it('wires explicit computer picker, Start Delivery, Reconcile Uncertain Outcome, and Manual Create Task in server/catalogue mode while hiding them in standalone', async () => {
    const connId = '22222222-2222-4222-8222-222222222222'
    const todoTask = trackerTask({
      key: 'todo-task',
      title: 'Ready task',
      status: 'not-started',
      board_column: 'todo',
      priority_key: 'p1',
    })
    const uncertainTask = trackerTask({
      id: 2,
      key: 'uncertain-task',
      title: 'Uncertain delivery task',
      status: 'in-progress',
      board_column: 'stopped',
      priority_key: 'p0',
      delivery: {
        status: TaskDeliveryStateOutStatus.stopped,
        ticketKey: null,
        reason: 'Server restarted',
        stop_context: null,
        needs_attention: true,
        stop_unconfirmed: false,
      },
    })
    dataMock([todoTask, uncertainTask], [])
    const baseImpl = mocks.callOperation.getMockImplementation()!
    let unresolved = [{ task_key: 'uncertain-task', handoff_id: 'hoff-7', invocation_id: null as string | null }]
    mocks.callOperation.mockImplementation(async (name, args, options) => {
      if (name === 'localRuntime.list') {
        return {
          items: [{
            project_id: 7,
            connection_id: connId,
            status: 'authorized',
            connection_state: unresolved.length ? 'needs_attention' : 'connected',
            needs_attention: unresolved.length > 0,
            needed_action: unresolved.length ? 'Confirm stopped and reconcile.' : null,
            unresolved_tasks: unresolved,
          }],
        }
      }
      if (name === 'tracker.startDelivery') {
        return { data: { task_key: args.task_key, status: 'queued', job_ref: 'job-1', message: 'Queued on computer.' }, project_id: 7, run_id: null }
      }
      if (name === 'localRuntime.reconcile') {
        unresolved = []
        uncertainTask.delivery = { ...uncertainTask.delivery!, needs_attention: false }
        return { task_key: args.task_key, connection_id: args.connection_id, reconciled: true }
      }
      if (name === 'tracker.createTask') {
        throw new ApiError('Upstream timeout', 504, {})
      }
      return baseImpl(name, args, options)
    })

    // Standalone hides server-only controls completely.
    const standalone = await render('/projects/7/tasks?detail=todo-task', true, true, true, false, false, false)
    expect(standalone.wrapper.findAll('button').some(b => b.text() === 'New task')).toBe(false)
    expect(popup().find('[aria-label="Connected delivery"]').exists()).toBe(false)
    expect(mocks.callOperation.mock.calls.some(([name]) => ['localRuntime.list', 'tracker.createTask', 'tracker.startDelivery', 'localRuntime.reconcile'].includes(name))).toBe(false)
    standalone.wrapper.unmount()
    mocks.callOperation.mockClear()

    // Catalogue mode exposes explicit computer selection, Start Delivery, Reconcile, and manual Create Task.
    const { wrapper } = await render('/projects/7/tasks?detail=todo-task', true, true, true, false, false, true)
    try {
      // Zero silent default computer: Start delivery starts disabled.
      expect(popup().get('[data-start-delivery]').attributes('disabled')).toBeDefined()
      // Explicitly select the computer via UiSelect trigger + option.
      await popup().get('[aria-label="Connected delivery"] button[aria-haspopup="listbox"]').trigger('click')
      await flushPromises()
      await popup().findAll('[role="option"]').find(option => option.text().includes(connId))!.trigger('click')
      await flushPromises()
      expect(popup().get('[data-start-delivery]').attributes('disabled')).toBeUndefined()
      await popup().get('[data-start-delivery]').trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.startDelivery',
        { project_id: 7, task_key: 'todo-task', connection_id: connId },
        expect.anything(),
      )

      // Open uncertain task and test Reconcile Uncertain Outcome with explicit null invocation_id.
      await popup().findAll('.ui-dialog__footer button').find(b => b.text() === 'Close')!.trigger('click')
      await flushPromises()
      await wrapper.get('[aria-label="Inspect task #2: Uncertain delivery task"]').trigger('click')
      await flushPromises()
      expect(popup().find('[data-reconcile-section]').exists()).toBe(true)
      expect(popup().get('[data-reconcile-submit]').attributes('disabled')).toBeDefined()
      await popup().get('[data-reconcile-section] input[type="checkbox"]').setValue(true)
      await popup().get('[data-reconcile-note]').setValue('Verified native run is stopped.')
      await flushPromises()
      expect(popup().get('[data-reconcile-submit]').attributes('disabled')).toBeUndefined()
      await popup().get('[data-reconcile-submit]').trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'localRuntime.reconcile',
        {
          project_id: 7,
          connection_id: connId,
          task_key: 'uncertain-task',
          handoff_id: 'hoff-7',
          invocation_id: null,
          confirmed_stopped: true,
          outcome_note: 'Verified native run is stopped.',
        },
        expect.anything(),
      )

      // Manual Create Task refreshes board on uncertain 504 without auto-retrying createTask.
      await popup().findAll('.ui-dialog__footer button').find(b => b.text() === 'Close')!.trigger('click')
      await flushPromises()
      const indexBefore = mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only).length
      await wrapper.findAll('button').find(b => b.text() === 'New task')!.trigger('click')
      await flushPromises()
      await popup().get('#create-task-title').setValue('Server task')
      await popup().get('#create-task-key').setValue('server-task-1')
      await popup().get('#tracker-create-task-form').trigger('submit')
      await flushPromises()
      expect(mocks.callOperation.mock.calls.filter(([name]) => name === 'tracker.createTask')).toHaveLength(1)
      const indexAfter = mocks.callOperation.mock.calls.filter(([name, args]) => name === 'tracker.get' && args.task_index_only).length
      expect(indexAfter).toBeGreaterThan(indexBefore)
      expect(popup().text()).toContain('not found')
    } finally {
      wrapper.unmount()
    }
  })

  it('discards retired runPlan.abort outcomes when auth identity changes mid-flight even without reset()', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.environmentId = 'env-1'
    auth.userId = 'user-a'
    auth.csrfToken = 'csrf-a'
    auth.state = { kind: 'ready' }
    let resolveAbort!: (value: unknown) => void
    mocks.callOperation.mockImplementationOnce(() => new Promise(done => { resolveAbort = done }))
    const refresh = vi.fn()
    const runAbort = useRunAbort()
    runAbort.reset()
    runAbort.show({ projectId: 7, runPlanId: 88, title: 'Server run', status: 'in-progress', automated: true }, refresh)
    const promise = runAbort.abort()
    await flushPromises()
    expect(mocks.callOperation).toHaveBeenCalledWith('runPlan.abort', {
      project_id: 7,
      run_plan_id: 88,
      reason: 'Aborted by operator.',
    })
    auth.userId = 'user-b'
    auth.csrfToken = 'csrf-b'
    resolveAbort({ data: { cancellation: { status: 'managed_stopped' } } })
    expect(await promise).toBe(false)
    expect(runAbort.outcome.value).toBeNull()
    expect(runAbort.error.value).toBeNull()
    expect(refresh).not.toHaveBeenCalled()
    runAbort.reset()
  })

  it('refuses refreshTaskContent after auth retirement without issuing tracker.get', async () => {
    const { wrapper, dialog } = await render('/projects/7/tasks?detail=task-a', false, false, false, false, false, true)
    try {
      const refreshContent = dialog().props('refreshContent') as (taskKey: string) => Promise<TrackerTask>
      expect(typeof refreshContent).toBe('function')
      mocks.callOperation.mockClear()
      const auth = useAuthStore()
      auth.userId = 'user-b'
      auth.csrfToken = 'csrf-b'
      await expect(refreshContent('task-a')).rejects.toThrow('no longer available')
      expect(mocks.callOperation).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('supports inline Codex delivery and review agents for fresh ordinary tasks in catalogueMode, hides them for workflow/retained tasks, and resets drafts on task/session change', async () => {
    const connId = '33333333-3333-4333-8333-333333333333'
    const freshA = trackerTask({
      id: 1,
      key: 'fresh-a',
      title: 'Fresh task A',
      status: 'not-started',
      board_column: 'todo',
      source_kind: 'manual',
      metadata_json: null,
    })
    const freshB = trackerTask({
      id: 2,
      key: 'fresh-b',
      title: 'Fresh task B',
      status: 'not-started',
      board_column: 'todo',
      source_kind: 'manual',
      metadata_json: null,
    })
    const retainedTask = trackerTask({
      id: 3,
      key: 'retained-task',
      title: 'Retained agents task',
      status: 'in-progress',
      board_column: 'stopped',
      source_kind: 'manual',
      metadata_json: {
        delivery: {
          status: 'stopped',
          agents: {
            delivery_agent: { name: 'saved-delivery', instructions: 'Build', host_key: 'codex' },
            review_agent: { name: 'saved-review', instructions: 'Review', host_key: 'codex' },
          },
        },
      },
    })
    const workflowTask = trackerTask({
      id: 4,
      key: 'workflow-42',
      title: 'Workflow task',
      status: 'in-progress',
      board_column: 'todo',
      source_kind: 'workflow',
      source_json: { run_plan_id: 42 },
    })
    const workflowMirror = trackerTicket({
      id: 40,
      task_id: 4,
      task_key: 'workflow-42',
      key: 'workflow-42-deliver',
      status: 'in-progress',
      source_kind: 'workflow',
      run_plan_id: 42,
      run_plan_step_id: 401,
      source_json: { run_plan_id: 42, run_plan_step_id: 401, step_id: 'deliver' },
    })
    dataMock([freshA, freshB, retainedTask, workflowTask], [workflowMirror])
    const baseImpl = mocks.callOperation.getMockImplementation()!
    mocks.callOperation.mockImplementation(async (name, args, options) => {
      if (name === 'localRuntime.list') {
        return {
          items: [{
            project_id: 7,
            connection_id: connId,
            status: 'authorized',
            connection_state: 'connected',
            unresolved_tasks: [],
          }],
        }
      }
      if (name === 'tracker.startDelivery') {
        return { data: { task_key: args.task_key, status: 'queued', message: 'Delivery started.' }, project_id: 7, run_id: null }
      }
      return baseImpl(name, args, options)
    })

    const { wrapper } = await render('/projects/7/tasks?detail=fresh-a', true, true, true, false, false, true)
    try {
      expect(popup().find('[data-inline-delivery-agents]').exists()).toBe(true)

      // Choose the authorized computer explicitly.
      await popup().get('[aria-label="Connected delivery"] button[aria-haspopup="listbox"]').trigger('click')
      await flushPromises()
      await popup().findAll('[role="option"]').find(option => option.text().includes(connId))!.trigger('click')
      await flushPromises()

      // Partial entry disables submit and shows inline validation feedback.
      await popup().get('[data-delivery-agent-name]').setValue('codex-builder')
      expect(popup().get('[data-start-delivery]').attributes('disabled')).toBeDefined()
      expect(popup().get('[data-inline-agents-error]').text()).toContain('both delivery and review')

      // Duplicate trimmed names keep submit disabled.
      await popup().get('[data-delivery-agent-instructions]').setValue('Implement changes')
      await popup().get('[data-review-agent-name]').setValue(' codex-builder ')
      await popup().get('[data-review-agent-instructions]').setValue('Review independently')
      expect(popup().get('[data-start-delivery]').attributes('disabled')).toBeDefined()
      expect(popup().get('[data-inline-agents-error]').text()).toContain('distinct')

      // Distinct trimmed names enable submit and emit only { name, instructions, host_key: 'codex' }.
      await popup().get('[data-review-agent-name]').setValue(' codex-reviewer ')
      expect(popup().get('[data-start-delivery]').attributes('disabled')).toBeUndefined()
      await popup().get('[data-start-delivery]').trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.startDelivery',
        {
          project_id: 7,
          task_key: 'fresh-a',
          connection_id: connId,
          delivery_agent: {
            name: 'codex-builder',
            instructions: 'Implement changes',
            host_key: 'codex',
          },
          review_agent: {
            name: 'codex-reviewer',
            instructions: 'Review independently',
            host_key: 'codex',
          },
        },
        expect.anything(),
      )

      // Switching from fresh-a to fresh-b resets inline agent drafts cleanly.
      await popup().findAll('.ui-dialog__footer button').find(b => b.text() === 'Close')!.trigger('click')
      await flushPromises()
      await wrapper.get('[aria-label="Inspect task #2: Fresh task B"]').trigger('click')
      await flushPromises()
      expect((popup().get('[data-delivery-agent-name]').element as HTMLInputElement).value).toBe('')
      expect((popup().get('[data-delivery-agent-instructions]').element as HTMLTextAreaElement).value).toBe('')
      expect((popup().get('[data-review-agent-name]').element as HTMLInputElement).value).toBe('')
      expect((popup().get('[data-review-agent-instructions]').element as HTMLTextAreaElement).value).toBe('')

      // Auth session change clears inline drafts immediately without Vue watchers.
      await popup().get('[data-delivery-agent-name]').setValue('temp-builder')
      await popup().get('[data-review-agent-name]').setValue('temp-reviewer')
      const auth = useAuthStore()
      auth.userId = 'user-b'
      auth.csrfToken = 'csrf-b'
      await flushPromises()
      expect((popup().get('[data-delivery-agent-name]').element as HTMLInputElement).value).toBe('')
      expect((popup().get('[data-review-agent-name]').element as HTMLInputElement).value).toBe('')
    } finally {
      wrapper.unmount()
    }

    // Retained-agents task and workflow task hide inline agent fields completely and never send them.
    for (const key of ['retained-task', 'workflow-42']) {
      mocks.callOperation.mockClear()
      const view = await render(`/projects/7/tasks?detail=${key}`, true, true, true, false, false, true)
      try {
        expect(popup().find('[data-inline-delivery-agents]').exists(), key).toBe(false)
        await popup().get('[aria-label="Connected delivery"] button[aria-haspopup="listbox"]').trigger('click')
        await flushPromises()
        await popup().findAll('[role="option"]').find(option => option.text().includes(connId))!.trigger('click')
        await flushPromises()
        await popup().get('[data-start-delivery]').trigger('click')
        await flushPromises()
        const startCall = mocks.callOperation.mock.calls.find(([name]) => name === 'tracker.startDelivery')
        expect(startCall, key).toBeDefined()
        expect(startCall![1]).not.toHaveProperty('delivery_agent')
        expect(startCall![1]).not.toHaveProperty('review_agent')
      } finally {
        view.wrapper.unmount()
      }
    }
  })

  it('gives browser auth.mode=server parity: hides capacity/contexts, enables inline agents, stops ordinary delivery via tracker.rejectTask, and retires on 403', async () => {
    const connId = '11111111-1111-4111-8111-111111111111'
    const freshTask = trackerTask({
      id: 1,
      key: 'browser-fresh',
      title: 'Browser fresh task',
      status: 'not-started',
      board_column: 'todo',
      source_kind: 'manual',
      metadata_json: null,
    })
    const activeTask = trackerTask({
      id: 2,
      key: 'browser-running',
      title: 'Browser running task',
      status: 'in-progress',
      board_column: 'in-progress',
      source_kind: 'manual',
      delivery: { status: TaskDeliveryStateOutStatus.running, needs_attention: false } as TrackerTask['delivery'],
    })
    let forceForbidden = false
    mocks.callOperation.mockReset()
    mocks.callOperation.mockImplementation(async (name: string, args: Record<string, unknown>) => {
      if (name === 'tracker.get') {
        if (forceForbidden) throw new ApiError('Forbidden', 403, null)
        if (args.task_key === 'browser-fresh') return trackerSnapshot([freshTask], [])
        if (args.task_key === 'browser-running') return trackerSnapshot([activeTask], [])
        return trackerSnapshot([freshTask, activeTask], [])
      }
      if (name === 'localRuntime.list') {
        return {
          items: [{ project_id: 7, connection_id: connId, status: 'authorized', connection_state: 'connected', unresolved_tasks: [] }],
        }
      }
      if (name === 'tracker.taskResults' || name === 'tracker.taskActivity') {
        return { project_id: 7, task_key: args.task_key, items: [], next_cursor: null, warnings: [], coverage: 'Recorded sources' }
      }
      if (name === 'tracker.startDelivery') {
        return { data: { status: 'queued', message: 'Browser delivery started.' }, project_id: 7, run_id: null }
      }
      if (name === 'tracker.rejectTask') {
        return { data: { task: { ...activeTask, status: 'aborted' } }, project_id: 7, run_id: null }
      }
      throw new Error(`Unexpected operation in server browser Work: ${name}`)
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.clientMode = null
    auth.environmentId = 'env-1'
    auth.userId = 'user-a'
    auth.csrfToken = 'csrf-a'
    auth.state = { kind: 'ready' }
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/tasks', component: TaskTrackerView }],
    })
    await router.push('/projects/7/tasks?detail=browser-fresh')
    await router.isReady()

    const wrapper = mount(TaskTrackerView, {
      attachTo: document.body,
      global: { plugins: [pinia, router], stubs: { teleport: true } },
    })
    await flushPromises()
    const popup = () => new DOMWrapper(document.body)
    try {
      // Zero tracker.deliveryCapacity or executionContext.list calls.
      expect(mocks.callOperation.mock.calls.map(([name]) => name)).not.toContain('tracker.deliveryCapacity')
      expect(mocks.callOperation.mock.calls.map(([name]) => name)).not.toContain('executionContext.list')
      expect(popup().text()).not.toContain('Task context')

      // Inline Codex agent fields are available in browser server mode (catalogueMode=false).
      expect(popup().find('[data-inline-delivery-agents]').exists()).toBe(true)
      await popup().get('[aria-label="Connected delivery"] button[aria-haspopup="listbox"]').trigger('click')
      await flushPromises()
      await popup().findAll('[role="option"]').find((option) => option.text().includes(connId))!.trigger('click')
      await popup().get('[data-delivery-agent-name]').setValue('browser-dev')
      await popup().get('[data-delivery-agent-instructions]').setValue('Implement')
      await popup().get('[data-review-agent-name]').setValue('browser-rev')
      await popup().get('[data-review-agent-instructions]').setValue('Review')
      await popup().get('[data-start-delivery]').trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.startDelivery',
        expect.objectContaining({
          project_id: 7,
          task_key: 'browser-fresh',
          connection_id: connId,
          delivery_agent: { name: 'browser-dev', instructions: 'Implement', host_key: 'codex' },
          review_agent: { name: 'browser-rev', instructions: 'Review', host_key: 'codex' },
        }),
        expect.anything(),
      )

      // Active ordinary task exposes Stop delivery and calls tracker.rejectTask without actor.
      await router.push('/projects/7/tasks?detail=browser-running')
      await flushPromises()
      await popup().get('[data-stop-delivery]').trigger('click')
      await flushPromises()
      const confirmBtn = popup()
        .findAll('[role="alertdialog"] button, [role="dialog"] button')
        .find((b) => b.text() === 'Stop delivery' && b.attributes('data-stop-delivery') === undefined)!
      await confirmBtn.trigger('click')
      await flushPromises()
      expect(mocks.callOperation).toHaveBeenCalledWith(
        'tracker.rejectTask',
        { project_id: 7, task_key: 'browser-running', reason: 'Aborted by operator.' },
        expect.anything(),
      )

      // 403 retires private board/detail state in browser server mode too.
      forceForbidden = true
      await wrapper.findAll('button').find((b) => b.text() === 'Refresh')!.trigger('click')
      await flushPromises()
      expect(wrapper.text()).not.toContain('Browser fresh task')
      expect(wrapper.text()).not.toContain('Browser running task')
    } finally {
      wrapper.unmount()
    }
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
