import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import SchedulesTab from './SchedulesTab.vue'
import ScheduleEditor from './ScheduleEditor.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { UiFormField, UiTextarea } from '@/components/ui'
import { useProjectsStore } from '@/stores/projects'
import { useSchedulesStore } from '@/stores/schedules'
import { agentStatsFixture } from '@/views/home/agentStatsFixtures'
import { WorkDurationOutCoverage } from '@/api'
import { openTrackerStatusStream } from '@/lib/task-tracker/liveEvents'

vi.mock('@/lib/task-tracker/liveEvents', () => ({ openTrackerStatusStream: vi.fn(() => ({ close: vi.fn() })) }))
const ORIG_FETCH = globalThis.fetch
let wrapper: VueWrapper | null = null
const job = {
  id: 1, project_id: 1, kind: 'stable-key', name: 'Daily learning review', template_key: 'core.review', goal: 'Review project learning',
  cron_expr: '0 22 * * *', timezone: 'America/Los_Angeles', enabled: true,
  next_run_at: '2026-11-10T06:00:00Z', last_run_at: null, last_run_status: null,
  inputs_json: { source: 'fixture' }, execution_json: { project_dir: '/synthetic/project', host_key: 'codex' },
  last_request_id: null, setup_issue: null,
}

async function mountTab(attach = false) {
  useProjectsStore().items = [{ id: 1, is_active: true, name: 'Project' }] as ReturnType<typeof useProjectsStore>['items']
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/schedules', component: SchedulesTab }, { path: '/projects/:id/tasks', component: { template: '<div>Work graph</div>' } }] })
  await router.push('/projects/1/schedules')
  await router.isReady()
  wrapper = mount(RouterView, { attachTo: attach ? document.body : undefined, global: { plugins: [router], stubs: { teleport: true } } })
  await flushPromises()
  return wrapper
}
function json(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }) }
function mockFetch(jobs: unknown[] = []) {
  globalThis.fetch = vi.fn(async (input) => {
    const path = String(input)
    if (path.includes('schedule.runs')) return json({ items: [], next_cursor: null })
    if (path.includes('project.get')) return json({ id: 1, project_dir: '/synthetic/project' })
    if (path.includes('projectAgent.list')) return json({ data: { project_id: 1, project_dir: '/synthetic/project', items: [] } })
    if (path.includes('workflow-templates/')) return json({ spec: { inputs: [{ key: 'source', name: 'Source', type: 'string', required: true }], agent_requirements: [], steps: [] } })
    if (path.includes('workflow-templates')) return json({ templates: [{ key: 'core.review', name: 'Project review' }] })
    return json(jobs)
  }) as typeof fetch
}

describe('Automations and Runs', () => {
  beforeEach(() => { setActivePinia(createPinia()); vi.mocked(openTrackerStatusStream).mockClear(); mockFetch() })
  afterEach(() => { wrapper?.unmount(); wrapper = null; globalThis.fetch = ORIG_FETCH; vi.restoreAllMocks(); vi.useRealTimers() })

  it.each(['in-progress', 'failed'])('passes the recorded %s run-plan identity to the same shared run action', async status => {
    const w = await mountTab()
    useSchedulesStore().runs = [{ project_id: 1, request_id: 77, run_plan_id: 456,
      schedule_name: 'Actual scheduled run', status, task_key: 'workflow-456' } as never]
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.getComponent(RunAbortAction).props('target')).toEqual({ projectId: 1, runPlanId: 456, taskKey: 'workflow-456',
      title: 'Actual scheduled run', status, automated: true })
    expect(w.getComponent(RunAbortAction).find('button').exists()).toBe(true)
  })

  it('retires an open confirmation on denial, recovers nearby and exposes actual run results with a matching accessible Work name', async () => {
    const w = await mountTab()
    const store = useSchedulesStore()
    const page = () => json({ items: [{ project_id: 1, request_id: 24, run_plan_id: 42, schedule_id: 5,
      schedule_name: 'Scheduled review', status: 'started', summary: 'Long result', task_key: 'workflow-42' }], next_cursor: 24 })
    globalThis.fetch = vi.fn<typeof fetch>().mockResolvedValueOnce(page())
      .mockResolvedValueOnce(json({ detail: 'Access revoked' }, 403))
      .mockImplementation(async input => String(input).includes('schedule.runs') ? page() : json([]))
    await store.refreshRuns(1)
    await w.get('#cs-tab-runs').trigger('click')
    await w.get('tbody [data-dropdown-trigger]').trigger('click')
    await w.get('[role="menuitem"]').trigger('click')
    expect(w.get('[role="dialog"]').text()).toContain('Abort run?')
    await store.refreshRuns(1)
    await flushPromises()
    expect(w.find('[role="dialog"]').exists()).toBe(false)
    expect(w.text()).not.toContain('Long result')
    await w.findAll('button').find(button => button.text().includes('Retry'))!.trigger('click')
    await flushPromises()
    expect(w.get('a').attributes('aria-label')).toContain('View in Work')
    await w.get('button[aria-label="View run 24"]').trigger('click')
    expect(w.get('[role="dialog"]').text()).toContain('Long result')
    expect(vi.mocked(globalThis.fetch).mock.calls.every(([path]) => !String(path).includes('runPlan.abort'))).toBe(true)
  })

  it.each(['row', 'inspector'])('restores keyboard focus after abort from the %s without duplicating recovery reads', async source => {
    const w = await mountTab(true)
    const row = { project_id: 1, request_id: 24, schedule_id: 1, run_plan_id: 42, schedule_name: 'Review', status: 'started' }
    const operations: string[] = []
    globalThis.fetch = vi.fn(async input => {
      if (String(input).includes('runPlan.abort')) {
        operations.push('abort')
        if (row.status === 'started') {
          row.status = 'aborted'
          return json({ detail: 'Stop not confirmed', data: { run_plan_id: 42, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } } }, 409)
        }
        return json({ data: { id: 42, status: 'aborted', cancellation: { status: 'managed_stopped' } } })
      }
      operations.push('read')
      return json({ items: [{ ...row, request_id: 25, run_plan_id: 43 }, row], next_cursor: null })
    }) as typeof fetch
    await useSchedulesStore().refreshRuns(1)
    await w.get('#cs-tab-runs').trigger('click')
    const view = w.get<HTMLButtonElement>('button[aria-label="View run 24"]')
    if (source === 'inspector') {
      view.element.focus()
      await view.trigger('click')
      await flushPromises()
    }
    const button = (name: string) => w.findAll('button').find(el => el.text() === name)!
    const fallback = source === 'inspector' ? button('Close') : view
    const focus = vi.spyOn(fallback.element as HTMLButtonElement, 'focus')
    const actions = w.get<HTMLButtonElement>((source === 'inspector' ? 'footer' : '[data-run-request="24"]') + ' [data-dropdown-trigger]')
    async function openPrompt() {
      actions.element.focus()
      await actions.trigger('click')
      await w.get('[role="menu"]').trigger('keydown', { key: 'Enter' })
      await flushPromises()
    }
    await openPrompt()
    await button('Cancel').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(document.activeElement).toBe(actions.element)
    await openPrompt()
    await button('Abort run').trigger('click')
    await flushPromises()
    await button('Retry abort').trigger('click')
    await flushPromises()
    await button('Done').trigger('click')
    await flushPromises()
    expect(operations).toEqual(['read', 'abort', 'read', 'read', 'abort', 'read'])
    expect(document.activeElement).toBe(fallback.element)
    expect(focus).toHaveBeenCalledWith({ preventScroll: true })
  })

  it.each(['original first', 'newest first', 'resumed', 'denied', 'transient', 'foreign', 'replaced', 'appended'])(
    'requires the latest full history read for recovery after overlapping refreshes (%s)', async outcome => {
      const w = await mountTab(true)
      const store = useSchedulesStore()
      const row = { project_id: 1, request_id: 24, run_plan_id: 42, schedule_name: 'Review', status: 'started' }
      const aborted = { ...row, status: 'aborted' }
      const page = (item = aborted) => json({ items: [item], next_cursor: item.request_id })
      let first!: (result: Response) => void
      let newest!: (result: Response) => void
      globalThis.fetch = vi.fn<typeof fetch>().mockResolvedValueOnce(page(row))
        .mockResolvedValueOnce(json({ detail: 'Stop not confirmed', data: { run_plan_id: 42, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } } }, 409))
        .mockImplementationOnce(() => new Promise(resolve => { first = resolve }))
        .mockImplementationOnce(() => new Promise(resolve => { newest = resolve }))
      await store.refreshRuns(1)
      await w.get('#cs-tab-runs').trigger('click')
      await w.get('tbody [data-dropdown-trigger]').trigger('click')
      await w.get('[role="menuitem"]').trigger('click')
      await w.findAll('button').find(button => button.text() === 'Abort run')!.trigger('click')
      await flushPromises()
      const poll = store.refreshRuns(1, outcome === 'appended')
      if (outcome === 'original first') {
        first(page())
        await flushPromises()
      }
      const pending = w.text().includes('Aborting')
      if (outcome === 'denied' || outcome === 'transient') newest(json({ detail: 'Failed' }, outcome === 'denied' ? 403 : 503))
      else if (outcome === 'resumed') newest(page(row))
      else if (outcome === 'foreign') newest(page({ ...aborted, project_id: 2 }))
      else if (outcome === 'replaced') newest(page({ ...aborted, run_plan_id: 43 }))
      else if (outcome === 'appended') newest(page({ ...aborted, request_id: 23 }))
      else newest(page())
      await poll
      await flushPromises()
      const recover = outcome.endsWith('first')
      const immediateRetry = w.text().includes('Retry abort')
      if (outcome !== 'original first') first(page(row))
      await flushPromises()
      expect(pending).toBe(true)
      expect(immediateRetry).toBe(recover)
      expect(w.find('[role="dialog"]').exists()).toBe(recover)
      expect(w.text().includes('Retry abort')).toBe(recover)
      expect(globalThis.fetch).toHaveBeenCalledTimes(4)
    },
  )

  it('keeps a schedule visible through a pending refresh and transient failure, then clears it and its editor on denied access', async () => {
    mockFetch([job])
    const w = await mountTab()
    const row = w.get('tbody tr').element
    let reply!: (value: Response) => void
    globalThis.fetch = vi.fn<typeof fetch>().mockImplementationOnce(() => new Promise(resolve => { reply = resolve }))
    const store = useSchedulesStore()
    const read = store.refresh(1)
    await flushPromises()
    expect(w.get('tbody tr').element).toBe(row)
    expect(w.text()).toMatch(/Refreshing/)
    reply(json({ detail: 'Temporary failure' }, 503))
    await read
    expect(w.get('tbody tr').element).toBe(row)
    expect(w.text()).toMatch(/stale|last accepted/i)
    mockFetch([job])
    await store.refresh(1)
    await w.get('input[aria-label="Search automations"]').setValue('not a schedule')
    expect(w.text()).toContain('No matching automations')
    await w.findAll('button').find(button => button.text() === 'Clear filters')!.trigger('click')
    await w.get('tbody button').trigger('click')
    await flushPromises()
    expect(w.findComponent(ScheduleEditor).exists()).toBe(true)
    globalThis.fetch = vi.fn<typeof fetch>().mockResolvedValueOnce(json({ detail: 'Access revoked' }, 403))
    await store.refresh(1)
    await flushPromises()
    expect(w.findComponent(ScheduleEditor).exists()).toBe(false)
    expect(w.text()).not.toContain(job.name)
    expect(w.findAll('button').find(button => button.text() === 'New automation')!.attributes('disabled')).toBeDefined()
  })

  it('opens only runs for a selected schedule even if other summaries match its name, including later pages', async () => {
    mockFetch([job])
    const w = await mountTab()
    const run = { project_id: 1, request_id: 24, schedule_name: 'Unrelated', schedule_id: 2, status: 'complete', summary: job.name }
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(json({ items: [run], next_cursor: 24 }))
      .mockResolvedValueOnce(json({ items: [{ ...run, request_id: 22, schedule_name: 'Previous name', schedule_id: 1 }], next_cursor: null }))
    await useSchedulesStore().refreshRuns(1)
    await w.get('table [data-dropdown-trigger]').trigger('click')
    await w.findAll('[role="menuitem"]').find(item => item.text() === 'View runs')!.trigger('click')
    expect(w.text()).not.toContain('Unrelated')
    expect(w.text()).toContain('No matching runs')
    await w.findAll('button').find(button => button.text() === 'Load more runs')!.trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Previous name')
    expect(w.text()).not.toContain('Unrelated')
    await w.get('[aria-label="Clear schedule filter"]').trigger('click')
    expect(w.text()).toContain('Unrelated')
  })

  it('restores a verified Work return after history arrives before the delayed list', async () => {
    useProjectsStore().items = [{ id: 1, name: 'Fixture', is_active: true }] as ReturnType<typeof useProjectsStore>['items']
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/schedules', component: SchedulesTab }] })
    const path = '/projects/1/schedules'
    await router.push(path)
    await router.isReady()
    const history = router.options.history
    history.replace(path, { ...history.state, scheduleReturn: { path, project: 1, task: 'workflow-42', schedule: 1, request: 24, plan: 42, trigger: 'detail', top: 0, query: 'Reading number', status: '', filter: null, count: 2 } })
    const run = { project_id: 1, request_id: 24, run_plan_id: 42, schedule_id: 1, schedule_name: 'Daily review', status: 'complete', task_key: 'workflow-42', summary: 'Reading number 8' }
    let list!: (value: Response) => void
    globalThis.fetch = vi.fn(async input => String(input).includes('schedule.runs')
      ? json({ items: [run, { ...run, request_id: 23, summary: 'Another result' }] })
      : new Promise<Response>(resolve => { list = resolve })) as typeof fetch
    wrapper = mount(RouterView, { attachTo: document.body, global: { plugins: [router], stubs: { teleport: true } } })
    await flushPromises()
    list(json([job]))
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>('input[aria-label="Search runs"]').element.value).toBe('Reading number')
    expect(wrapper.get('tbody tr').text()).toContain('Reading number 8')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(document.activeElement).toBe(wrapper.get('button[aria-label="View run 24"]').element)
  })

  it('refreshes the full loaded range before reconciling the inspected run', async () => {
    const w = await mountTab()
    const store = useSchedulesStore()
    const run = { project_id: 1, schedule_name: 'Daily', schedule_id: 1, task_key: 'workflow-42', run_plan_id: 42, status: 'complete' }
    const first = () => json({ items: Array.from({ length: 50 }, (_, n) => ({ ...run, request_id: 70 - n })), next_cursor: 21 })
    const second = (summary: string) => json({ items: [{ ...run, request_id: 20, summary }], next_cursor: null })
    let reply!: (r: Response) => void
    globalThis.fetch = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(first()).mockResolvedValueOnce(second('Old result'))
      .mockResolvedValueOnce(first()).mockImplementationOnce(() => new Promise(resolve => { reply = resolve }))
      .mockResolvedValueOnce(first()).mockResolvedValueOnce(json({ items: [], next_cursor: null }))
    await store.refreshRuns(1)
    await store.refreshRuns(1, true)
    await w.get('#cs-tab-runs').trigger('click')
    await w.get('[aria-label="View run 20"]').trigger('click')
    const panel = w.get('aside').element
    const refreshing = store.refreshRuns(1)
    await flushPromises()
    expect(w.get('aside').element).toBe(panel)
    expect(w.get('aside').text()).toContain('Old result')
    reply(second('Fresh result'))
    expect(await refreshing).toBe(true)
    expect(w.get('aside').element).toBe(panel)
    expect(w.get('aside').text()).toContain('Fresh result')
    await store.refreshRuns(1)
    expect(w.find('aside').exists()).toBe(false)
    expect(store.runs).toHaveLength(50)
  })

  it.each(['refresh', 'link', 'detail', 'removed', 'denied'] as const)('reads through the same tail after a new request arrives during %s', async action => {
    const ids = Array.from({ length: 130 }, (_, index) => 199 - index)
    const cursors: (number | null)[] = []
    let status = 200
    globalThis.fetch = vi.fn(async (url, init) => {
      if (!String(url).includes('schedule.runs')) return json([job])
      const { after_id: after, limit } = JSON.parse(String(init?.body)).arguments
      cursors.push(after ?? null)
      if (after === 101 && status !== 200) return json({ detail: 'Last page unavailable' }, status)
      const page = ids.filter(id => !after || id < after)
      const items = page.slice(0, limit).map(id => ({
        project_id: 1, request_id: id, run_plan_id: id, schedule_id: 1,
        schedule_name: 'Review ' + id, task_key: 'workflow-' + id, status: 'complete',
      }))
      return json({ items, next_cursor: page.length > limit ? items.at(-1)?.request_id : null })
    }) as typeof fetch
    const w = await mountTab(true)
    const router = w.vm.$router
    const store = useSchedulesStore()
    await w.get('#cs-tab-runs').trigger('click')
    await store.refreshRuns(1, true)
    expect(store.runs.at(-1)?.request_id).toBe(100)
    // A Work link from an earlier page must also restore the loaded tail.
    const target = action === 'link' ? 170 : 100
    await w.get('[aria-label="Search runs"]').setValue('Review ' + target)
    const trigger = '[data-run-request="' + target + '"] [data-run-trigger="' + (action === 'link' ? 'link' : 'detail') + '"]'
    await w.get(trigger).trigger('click'); await flushPromises()
    ids.unshift(200)
    if (action === 'refresh') {
      const drawer = w.get('aside').element
      status = 503
      expect(await store.refreshRuns(1)).toBe(false)
      expect(w.get('aside').element).toBe(drawer)
      expect(w.get('aside').text()).toContain('Last page unavailable')
      expect(store.runs[0]?.request_id).toBe(199)
      status = 200
      await w.findAll('aside button').find(button => button.text() === 'Retry')!.trigger('click')
      await flushPromises()
      expect(w.get('aside').element).toBe(drawer)
      expect(store.runs[0]?.request_id).toBe(200)
      expect(cursors.slice(-3)).toEqual([null, 151, 101])
      ids.splice(ids.indexOf(100), 1)
      await store.refreshRuns(1)
      expect(w.find('aside').exists()).toBe(false)
      expect(w.find(trigger).exists()).toBe(false)
      return
    }
    if (action !== 'link') {
      await w.get('aside a.work-link').trigger('click'); await flushPromises()
    }
    expect(router.currentRoute.value.query.task).toBe('workflow-' + target)
    if (action === 'detail') status = 503
    if (action === 'denied') status = 403
    if (action === 'removed') ids.splice(ids.indexOf(target), 1)
    router.back()
    await flushPromises(); await flushPromises()
    if (action === 'removed' || action === 'denied') {
      expect(cursors.slice(-3)).toEqual([null, 151, 101])
      expect(w.get<HTMLInputElement>('[aria-label="Search runs"]').element.value).toBe('')
      expect(w.find(trigger).exists()).toBe(false)
      expect(router.options.history.state.scheduleReturn).toBeNull()
      if (action === 'denied') {
        expect(store.runs).toHaveLength(0)
        expect(store.nextCursor).toBeNull()
      }
      return
    }
    if (action === 'detail') {
      expect(w.text()).toContain('Last page unavailable')
      status = 200
      await w.findAll('button').find(button => button.text() === 'Retry')!.trigger('click')
      await flushPromises()
    }
    expect(cursors.slice(-3)).toEqual([null, 151, 101])
    expect(w.get<HTMLInputElement>('[aria-label="Search runs"]').element.value).toBe('Review ' + target)
    expect(document.activeElement).toBe(w.get(trigger).element)
    expect(store.runs.at(-1)?.request_id).toBe(100)
  })

  it('forgets the inspected run after dismissal and unrelated navigation', async () => {
    const w = await mountTab()
    const router = w.vm.$router
    useSchedulesStore().runs = [{ project_id: 1, schedule_id: 1, request_id: 7, run_plan_id: 77,
      task_key: 'workflow-77', schedule_name: 'Recent', status: 'complete' } as never]
    document.body.append(w.element)
    await w.get('#cs-tab-runs').trigger('click')
    await w.get('[aria-label="View run 7"]').trigger('click')
    await w.findAll('aside button').find(button => button.text() === 'Close')!.trigger('click')
    await w.get('#cs-tab-automations').trigger('click')
    await router.push('/projects/1/tasks')
    router.back()
    await flushPromises()
    await flushPromises()
    expect(w.get('#cs-tab-automations').attributes('aria-selected')).toBe('true')
    w.element.remove()
  })

  it('has exactly two standard tabs, explicit empty states and keyboard activation', async () => {
    const w = await mountTab()
    expect(w.findAll('[role="tab"]').map(tab => tab.text())).toEqual(['Automations', 'Runs'])
    expect(w.text()).toContain('No automations yet')
    expect(w.text()).toContain('Runs only while StackOS is open. Missed runs are skipped.')
    await w.get('#cs-tab-runs').trigger('keydown', { key: 'Enter' })
    expect(w.get('#cs-tab-runs').attributes('aria-selected')).toBe('true')
    expect(w.text()).toContain('No runs yet')
  })

  it('renders actual task usage without summing, exact Work links and missing links', async () => {
    const w = await mountTab()
    const store = useSchedulesStore()
    const metrics = agentStatsFixture().totals
    const run = { active_execution: null, project_id: 1, run_id: null, run_plan_id: 1, schedule_id: 1, started_at: null, ended_at: null, template_key: null, workflow_title: null }
    store.runs = [
      { ...run, request_id: 1, schedule_name: 'Very long review name '.repeat(10), task_key: 'workflow-123', status: 'complete', agent_stats: metrics, duration_seconds: 0, work_duration: { coverage: WorkDurationOutCoverage.complete, total_seconds: 0, recorded_intervals: 1, unavailable_intervals: 0, observed_at: null, endpoint_at: null } },
      { ...run, request_id: 2, schedule_name: 'Unknown usage', task_key: null, status: 'failed', agent_stats: null, duration_seconds: null, work_duration: null, started_at: '2026-11-01T00:00:00Z', ended_at: '2026-11-09T00:00:00Z' },
    ] as unknown as typeof store.runs
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.findAllComponents(AgentUsageSummary)[0].props('metrics')).toEqual(metrics)
    expect(w.get('a').attributes('href')).toBe('/projects/1/tasks?view=graph&task=workflow-123')
    expect(w.get('table').text()).toContain('Work time')
    expect(w.get('[aria-label="Work time: 0m"]').text()).toBe('0m')
    expect(w.get('[aria-label="Work time: N/A · Unavailable"]').text()).toBe('N/A')
    expect(w.get('table').text()).toContain('N/A')
    expect(w.get('table').text()).toContain('Not reported')
    expect(w.get('table').findAll('canvas')).toHaveLength(3)
    await w.get('input[aria-label="Search runs"]').setValue('Unknown')
    expect(w.get('table').findAll('tbody tr')).toHaveLength(1)
    expect(w.find('a').exists()).toBe(false)
  })

  it('patches live and retained traces through one shared subscription and releases it', async () => {
    const w = await mountTab()
    const store = useSchedulesStore()
    store.runs = [{ request_id: 1, schedule_name: 'Actual run', task_key: 'workflow-1', status: 'in-progress', agent_stats: null }] as typeof store.runs
    const stream = vi.mocked(openTrackerStatusStream).mock.calls[0][0]
    const metrics = agentStatsFixture().totals
    stream.onUsage?.({ tasks: [{ key: 'workflow-1', agent_stats: metrics, active_execution: null, work_duration: { coverage: WorkDurationOutCoverage.partial, total_seconds: 1200, recorded_intervals: 2, unavailable_intervals: 1, observed_at: null, endpoint_at: null } }], tickets: [] })
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.findAllComponents(AgentUsageSummary)[0].props('metrics')).toEqual(metrics)
    expect(w.get('[aria-label="Work time: 20m"]').text()).toBe('20m')
    expect(openTrackerStatusStream).toHaveBeenCalledTimes(1)
    expect(globalThis.fetch).toHaveBeenCalledTimes(2)
    const close = vi.mocked(openTrackerStatusStream).mock.results[0].value.close
    w.unmount(); wrapper = null
    expect(close).toHaveBeenCalledOnce()
  })

  it('shows readable configuration and safely reports a rejected enable', async () => {
    mockFetch([job])
    const w = await mountTab()
    expect(w.get('table').text()).toContain('Every day at 10:00 PM')
    globalThis.fetch = vi.fn(async () => json({ detail: 'Workflow needs setup' }, 422)) as typeof fetch
    await w.get('table [role="switch"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Workflow needs setup')
    expect(w.get('table [role="switch"]').attributes('aria-checked')).toBe('true')
  })
  it('keeps missing, setup, failure and success results readable with exact result times', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-10T12:00:00Z'))
    const last_run_at = '2026-11-10T06:00:00Z'
    mockFetch([
      { ...job, id: 1 },
      { ...job, id: 2, setup_issue: 'Workflow needs setup', last_run_at },
      { ...job, id: 3, last_run_status: 'failed', last_run_at },
      { ...job, id: 4, last_run_status: 'success', last_run_at },
    ])
    const w = await mountTab()
    const cells = w.findAll('tbody tr').map(row => row.findAll('td')[3]!)
    expect(cells.map(cell => cell.text())).toEqual(['—', expect.stringContaining('Needs setup'), expect.stringContaining('Failed'), expect.stringContaining('Success')])
    for (const cell of cells.slice(1)) {
      expect(cell.get('span[title]:not(.ui-badge)').attributes('title')).toBe(new Date(last_run_at).toLocaleString())
      expect(cell.get('span[title]:not(.ui-badge)').text()).toBe('6h ago')
    }
  })

  it('preserves live usage arriving while the initial history response is pending', async () => {
    let respond!: (response: Response) => void
    globalThis.fetch = vi.fn(async input => String(input).includes('schedule.runs') ? new Promise<Response>(resolve => { respond = resolve }) : json([])) as typeof fetch
    const w = await mountTab()
    const metrics = agentStatsFixture().totals
    const stream = vi.mocked(openTrackerStatusStream).mock.calls[0][0]
    stream.onUsage?.({ tasks: [{ key: 'workflow-1', agent_stats: metrics, active_execution: null }], tickets: [] })
    respond(json({ items: [{ project_id: 1, request_id: 1, task_key: 'workflow-1', schedule_name: 'Run', status: 'complete', agent_stats: null }], next_cursor: null }))
    await flushPromises()
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.findAllComponents(AgentUsageSummary)[0].props('metrics')).toEqual(metrics)
  })

  it('saves an edited draft under the stable key and preserves execution overrides', async () => {
    mockFetch([job])
    const w = await mountTab()
    await w.get('table [data-dropdown-trigger]').trigger('click')
    await w.get('table [role="menuitem"]').trigger('click')
    await flushPromises()
    const save = vi.spyOn(useSchedulesStore(), 'save').mockResolvedValue()
    const editor = w.getComponent(ScheduleEditor)
    await editor.get('form').trigger('submit')
    await flushPromises()
    expect(save).toHaveBeenCalledWith(1, expect.objectContaining({ kind: 'stable-key', name: job.name, inputs_json: job.inputs_json, execution_json: job.execution_json }))
    expect(w.findComponent(ScheduleEditor).exists()).toBe(false)
  })

  it('blocks a stale draft until explicit reload and accepts status-only refreshes', async () => {
    mockFetch([job])
    const w = await mountTab()
    await w.get('.schedule-name').trigger('click'); await flushPromises()
    const store = useSchedulesStore()
    const save = vi.spyOn(store, 'save').mockResolvedValue()
    const name = () => w.get<HTMLInputElement>('form input[data-autofocus]')
    await name().setValue('Unsaved edit')
    const current = { ...job, goal: 'Updated elsewhere', execution_json: { ...job.execution_json, host_key: 'claude-code' } }
    mockFetch([current])
    await store.refresh(1)
    await w.get('form').trigger('submit')
    expect(save).not.toHaveBeenCalled()
    expect(name().element.value).toBe('Unsaved edit')
    await w.findAll('button').find(button => button.text() === 'Reload automation')!.trigger('click')
    await w.findAll('button').find(button => button.text() === 'Discard edits')!.trigger('click')
    await flushPromises()
    expect(name().element.value).toBe(job.name)
    await name().setValue('Reconciled')
    mockFetch([{ ...current, last_run_status: 'started', last_request_id: 428 }])
    await store.refresh(1)
    await w.get('form').trigger('submit'); await flushPromises()
    expect(save).toHaveBeenCalledWith(1, expect.objectContaining({ name: 'Reconciled', goal: current.goal, execution_json: current.execution_json }))
  })

  it('requires a goal rather than workflow business inputs before enabling', async () => {
    mockFetch([job])
    const w = await mountTab()
    await w.get('table [data-dropdown-trigger]').trigger('click')
    await w.get('table [role="menuitem"]').trigger('click')
    await flushPromises()
    const save = vi.spyOn(useSchedulesStore(), 'save')
    const editor = w.getComponent(ScheduleEditor)
    const goal = editor.findAllComponents(UiFormField).find(field => field.props('label') === 'Goal / instructions')!
    await goal.getComponent(UiTextarea).get('textarea').setValue('')
    await editor.get('form').trigger('submit')
    await flushPromises()
    expect(goal.props('error')).toContain('Enter a goal')
    expect(editor.findAll('textarea')).toHaveLength(1)
    expect(save).not.toHaveBeenCalled()
  })

  it('renders request-only native result/usage and never replaces it with linked task counters', async () => {
    const w = await mountTab(); const store = useSchedulesStore()
    store.runs = [
      { request_id: 101, schedule_name: 'Prompt run', template_key: null, run_plan_id: null, task_key: null, status: 'resolved', request_status: 'resolved', summary: '<b>Actual result</b>', duration_seconds: 12,
        native_execution: { thread_id: 'native-session-101' }, usage: { status: 'measured', measured: { input: 100, output: 0, cache_read: null } } },
      { request_id: 102, schedule_name: 'Linked native run', run_plan_id: 12, task_key: 'workflow-12', status: 'failed', request_status: 'failed', error: 'Native launch failed', native_execution: { thread_id: 'native-session-102' }, agent_stats: null, usage: null },
    ] as unknown as typeof store.runs
    store.applyUsage({ tasks: [{ key: 'workflow-12', agent_stats: agentStatsFixture().totals, active_execution: null }], tickets: [] })
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.findAllComponents(AgentUsageSummary)).toHaveLength(0)
    const first = w.get('tbody tr')
    expect(first.text()).toContain('Prompt'); expect(first.text()).toContain('Resolved'); expect(first.text()).toContain('Request #101')
    expect(first.findAll('dd').map(item => item.text())).toEqual(['100', 'Not reported', '0'])
    expect(first.find('b').exists()).toBe(false); expect(first.text()).toContain('<b>Actual result</b>')
    expect(first.find('a').exists()).toBe(false); expect(first.findComponent(RunAbortAction).exists()).toBe(false)
    expect(w.get('table').text()).toContain('Native launch failed')
    expect(w.get('table').findAll('a').map(link => link.attributes('href'))).toEqual(['/projects/1/tasks?view=graph&task=workflow-12'])
  })

  it('does not present a failed initial read as an empty history', async () => {
    globalThis.fetch = vi.fn(async () => json({ detail: 'Read unavailable' }, 503)) as typeof fetch
    const w = await mountTab()
    expect(w.text()).toContain('Automation list unavailable. Refresh to retry.')
    expect(w.text()).not.toContain('No automations yet')
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.text()).toContain('Run history unavailable. Refresh to retry.')
    expect(w.text()).not.toContain('No runs yet')
  })
})
