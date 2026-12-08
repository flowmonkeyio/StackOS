import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import SchedulesTab from './SchedulesTab.vue'
import ScheduleEditor from './ScheduleEditor.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { UiConfirmDialog, UiDropdownMenu, UiFormField, UiTextarea } from '@/components/ui'
import { useSchedulesStore } from '@/stores/schedules'
import { agentStatsFixture } from '@/views/home/agentStatsFixtures'
import { WorkDurationOutCoverage } from '@/api'
import { openTrackerStatusStream } from '@/lib/task-tracker/liveEvents'
import { useAuthStore } from '@/stores/auth'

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

async function mountTab() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/schedules', component: SchedulesTab }, { path: '/projects/:id/tasks', component: { template: '<div>Work graph</div>' } }] })
  await router.push('/projects/1/schedules')
  await router.isReady()
  wrapper = mount(RouterView, { global: { plugins: [router], stubs: { teleport: true } } })
  await flushPromises()
  return wrapper
}
function json(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }) }
function mockFetch(jobs: unknown[] = []) {
  globalThis.fetch = vi.fn(async (input) => {
    const path = String(input)
    if (path.includes('schedule.list')) return json({ items: jobs })
    if (path.includes('schedule.runs')) return json({ items: [], next_cursor: null })
    if (path.includes('localRuntime.list')) return json({ items: [] })
    if (path.includes('workflowTemplate.list')) return json({ templates: [{ key: 'core.review', name: 'Project review' }] })
    if (path.includes('project.get')) return json({ id: 1, project_dir: '/synthetic/project' })
    if (path.includes('projectAgent.list')) return json({ data: { project_id: 1, project_dir: '/synthetic/project', items: [] } })
    if (path.includes('workflow-templates/')) return json({ spec: { inputs: [{ key: 'source', name: 'Source', type: 'string', required: true }], agent_requirements: [], steps: [] } })
    if (path.includes('workflow-templates')) return json({ templates: [{ key: 'core.review', name: 'Project review' }] })
    return json(jobs)
  }) as typeof fetch
}

describe('Automations and Runs', () => {
  it('clears an open private draft after the routed project loses authority', async () => {
    useAuthStore().clientMode = 'desktop-catalogue'
    const w = await mountTab()
    await w.findAll('button').find(button => button.text() === 'New automation')!.trigger('click')
    await flushPromises()
    await w.get('textarea').setValue('Private project draft')
    globalThis.fetch = vi.fn(async () => json({ detail: 'Not found' }, 404)) as typeof fetch
    await w.get('[aria-label="Refresh automations"]').trigger('click'); await flushPromises()
    expect(useSchedulesStore().currentProjectId).toBeNull()
    expect(w.findAll('textarea').map(field => (field.element as HTMLTextAreaElement).value)).not.toContain('Private project draft')
  })
  it.each([
    ['list', 'editor'], ['runs', 'editor'], ['mutation', 'editor'],
    ['list', 'removal'], ['runs', 'removal'], ['mutation', 'removal'],
  ])('clears private %s/%s content on a current authority denial', async (boundary, state) => {
    useAuthStore().clientMode = 'desktop-catalogue'
    mockFetch([{ ...job, name: 'Private automation name', goal: 'Private saved goal' }])
    const w = await mountTab()
    const menu = w.getComponent(UiDropdownMenu)
    menu.props('items').find(item => item.key === (state === 'editor' ? 'edit' : 'remove'))!.onSelect!()
    await flushPromises()
    const removal = () => w.findAllComponents(UiConfirmDialog).find(dialog => dialog.props('title') === 'Remove automation?')!
    if (state === 'editor') expect(w.get('textarea').element).toHaveProperty('value', 'Private saved goal')
    else expect(removal().props('description')).toContain('Private automation name')
    globalThis.fetch = vi.fn(async () => json({ detail: 'Not found' }, 404)) as typeof fetch
    const store = useSchedulesStore()
    if (boundary === 'list') await store.refresh(1)
    else if (boundary === 'runs') await store.refreshRuns(1)
    else await expect(store.toggle(1, job.id, false)).rejects.toThrow()
    await flushPromises()
    expect(w.findComponent(ScheduleEditor).exists()).toBe(false)
    expect(removal().props('modelValue')).toBe(false)
    expect(removal().props('description')).not.toContain('Private automation name')
    expect(w.text()).toContain('Project access is unavailable')
    mockFetch([])
    await store.refresh(1); await flushPromises()
    await w.findAll('button').find(button => button.text() === 'New automation')!.trigger('click'); await flushPromises()
    expect(w.get('textarea').element).toHaveProperty('value', '')
  })
  it('retains an open private draft during transient list failure', async () => {
    useAuthStore().clientMode = 'desktop-catalogue'
    const w = await mountTab()
    await w.findAll('button').find(button => button.text() === 'New automation')!.trigger('click'); await flushPromises()
    await w.get('textarea').setValue('Transient private draft')
    globalThis.fetch = vi.fn(async () => json({ detail: 'Unavailable' }, 503)) as typeof fetch
    await useSchedulesStore().refresh(1); await flushPromises()
    expect(w.get('textarea').element).toHaveProperty('value', 'Transient private draft')
    expect(useSchedulesStore().accessDenied).toBe(false)
  })
  it('uses bounded catalogue reads and focused Work links without stream or abort consumers', async () => {
    useAuthStore().clientMode = 'desktop-catalogue'
    const w = await mountTab()
    expect(openTrackerStatusStream).not.toHaveBeenCalled()
    expect(w.text()).toContain('The server manages this schedule.')
    useSchedulesStore().runs = [{ project_id: 1, request_id: 77, run_plan_id: 456, schedule_name: 'Recorded run', status: 'in-progress', task_key: 'workflow-456' } as never]
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.findComponent(RunAbortAction).exists()).toBe(false)
    expect(w.get('a').attributes('href')).toBe('/projects/1/tasks?detail=workflow-456')
    const urls = vi.mocked(fetch).mock.calls.map(([path]) => String(path))
    expect(urls.every(path => path.includes('schedule.list') || path.includes('schedule.runs'))).toBe(true)
  })
  it('requires Refresh automations rather than a Runs read to reconcile uncertainty', async () => {
    useAuthStore().clientMode = 'desktop-catalogue'
    const w = await mountTab()
    const store = useSchedulesStore()
    store.uncertain = true
    await w.get('#cs-tab-runs').trigger('click')
    await w.get('[aria-label="Refresh runs"]').trigger('click'); await flushPromises()
    expect(store.uncertain).toBe(true)
    await w.get('#cs-tab-automations').trigger('click')
    await w.get('[aria-label="Refresh automations"]').trigger('click'); await flushPromises()
    expect(store.uncertain).toBe(false)
  })
  beforeEach(() => { setActivePinia(createPinia()); vi.mocked(openTrackerStatusStream).mockClear(); mockFetch() })
  afterEach(() => { wrapper?.unmount(); wrapper = null; globalThis.fetch = ORIG_FETCH; vi.restoreAllMocks() })

  it('passes the recorded run-plan identity to the same shared run action', async () => {
    const w = await mountTab()
    useSchedulesStore().runs = [{ project_id: 1, request_id: 77, run_plan_id: 456,
      schedule_name: 'Actual scheduled run', status: 'in-progress', task_key: 'workflow-456' } as never]
    await w.get('#cs-tab-runs').trigger('click')
    expect(w.getComponent(RunAbortAction).props('target')).toEqual({ projectId: 1, runPlanId: 456,
      title: 'Actual scheduled run', status: 'in-progress', automated: true })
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
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-11T00:00:00Z'))
    try {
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
        expect(cell.get('.text-xs[title]').attributes('title')).toMatch(/11\/9\/2026|11\/10\/2026/)
        expect(cell.get('.text-xs[title]').text()).toMatch(/ago/)
      }
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves live usage arriving while the initial history response is pending', async () => {
    let respond!: (response: Response) => void
    globalThis.fetch = vi.fn(async input => String(input).includes('schedule.runs') ? new Promise<Response>(resolve => { respond = resolve }) : json([])) as typeof fetch
    const w = await mountTab()
    const metrics = agentStatsFixture().totals
    const stream = vi.mocked(openTrackerStatusStream).mock.calls[0][0]
    stream.onUsage?.({ tasks: [{ key: 'workflow-1', agent_stats: metrics, active_execution: null }], tickets: [] })
    respond(json({ items: [{ request_id: 1, task_key: 'workflow-1', schedule_name: 'Run', status: 'complete', agent_stats: null }], next_cursor: null }))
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

  it('preserves a connected computer target when editing without a server-local folder', async () => {
    const connected = { ...job, execution_json: { connection_id: '00000000-0000-0000-0000-000000000001', host_key: 'codex' } }
    mockFetch([connected])
    const w = await mountTab()
    await w.get('table [data-dropdown-trigger]').trigger('click')
    await w.get('table [role="menuitem"]').trigger('click')
    await flushPromises()
    const save = vi.spyOn(useSchedulesStore(), 'save').mockResolvedValue()
    await w.getComponent(ScheduleEditor).get('form').trigger('submit')
    await flushPromises()
    expect(save).toHaveBeenCalledWith(1, expect.objectContaining({ execution_json: connected.execution_json }))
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
