import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import CatalogueRoot from './CatalogueRoot.vue'
import { useAuthStore, registerAuthStoreWithClient } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import { useToastsStore } from '@/stores/toasts'
import { clearAuthStore } from '@/lib/client'
import { createMemoryHistory, createRouter } from 'vue-router'
import TaskTrackerView from '@/views/TaskTrackerView.vue'
import SchedulesTab from '@/views/project-detail/SchedulesTab.vue'
import { useRunAbort } from '@/composables/useRunAbort'

afterEach(() => { useRunAbort().reset(); vi.unstubAllGlobals(); clearAuthStore(); document.body.innerHTML = '' })
function json(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }) }
const row = (id: number, name: string) => ({ id, name, is_active: true, order_index: id })
async function setup() {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  registerAuthStoreWithClient(auth)
  await auth.bootstrap()
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/projects/:id/tasks', component: TaskTrackerView },
    { path: '/projects/:id/schedules', component: SchedulesTab },
  ] })
  await router.push('/')
  await router.isReady()
  const wrapper = mount(CatalogueRoot, { attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  return { auth, router, projects: useProjectsStore(pinia), wrapper,
    click: async (label: string) => { await wrapper.findAll('button').find(b => b.text() === label)!.trigger('click'); await flushPromises() } }
}

it('uses trusted local bootstrap and paged explicit selection without automatic shell readers', async () => {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    calls.push(path)
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-a')
    return path.includes('after=1')
      ? json({ items: [row(2, 'Second')], next_cursor: null, total_estimate: 2 })
      : json({ items: [row(1, 'First')], next_cursor: 1, total_estimate: 2 })
  }))
  const { auth, projects, wrapper, click } = await setup()
  expect(auth.clientMode).toBe('desktop-catalogue')
  expect(wrapper.text()).toContain('First')
  expect(wrapper.findAll('a')).toHaveLength(0)
  expect(wrapper.findAll('li button')).toHaveLength(1)
  expect(projects.activeProjectId).toBeNull()
  await click('Load more')
  expect(wrapper.findAll('li').map(li => li.text())).toEqual(['First', 'Second'])
  expect(calls).toEqual(['/api/v1/auth/ui-token', '/api/v1/auth/session', '/api/v1/projects?limit=50', '/api/v1/projects?limit=50&after=1'])
  wrapper.unmount()
})

it('reaches Automations and returns to Work without mounting standalone consumers', async () => {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    calls.push(path)
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (path.includes('schedule.list')) return json({ items: [] })
    if (path.includes('schedule.runs')) return json({ items: [], next_cursor: null })
    if (path.includes('tracker.get')) return json({ data: { tracker: { project_id: 1 }, tasks: [] } })
    if (path.startsWith('/api/v1/projects?')) return json({ items: [row(1, 'First')], next_cursor: null, total_estimate: 1 })
    throw new Error(`Unadmitted consumer ${path}`)
  }))
  const { router, wrapper, click } = await setup()
  await click('First'); await click('Automations')
  expect(router.currentRoute.value.path).toBe('/projects/1/schedules')
  expect(wrapper.text()).toContain('No automations yet')
  expect(calls).toContain('/api/v1/operations/schedule.list/call')
  await click('Work')
  expect(router.currentRoute.value.path).toBe('/projects/1/tasks')
  expect(calls.some(path => /project.get|stream|abort|graph|projectAgent/.test(path))).toBe(false)
  wrapper.unmount()
})

it('clears and fences delayed old-account rows across logout and replacement', async () => {
  let resolve!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (path.endsWith('logout')) return json({ status: 'signed_out' })
    return new Promise<Response>(r => { resolve = r })
  }))
  const { auth, projects, wrapper, click } = await setup()
  expect(wrapper.text()).toContain('Loading projects')
  await click('Sign out')
  auth.userId = 'b'; auth.csrfToken = 'csrf-b'; auth.state = { kind: 'ready' }
  resolve(json({ items: [row(1, 'Private A')], next_cursor: null, total_estimate: 1 }))
  await flushPromises()
  expect(projects.items).toEqual([])
  expect(wrapper.text()).not.toContain('Private A')
  expect(projects.activeProjectId).toBeNull()
  wrapper.unmount()
})

it('renders empty, unavailable, expired and unconfirmed logout states truthfully', async () => {
  let failure = 0
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (failure) return json({ detail: { code: failure === 401 ? 'session_expired_or_invalid' : 'server_unavailable' } }, failure)
    return json({ items: [], next_cursor: null, total_estimate: 0 })
  }))
  const { auth, wrapper, click } = await setup()
  expect(wrapper.text()).toContain('No projects yet.')
  failure = 503
  await click('Refresh')
  expect(wrapper.text()).toContain('Could not load projects')
  await click('Sign out')
  expect(wrapper.text()).toContain('Sign-out was not confirmed')
  expect(wrapper.text()).not.toContain('No projects yet.')
  expect(auth.csrfToken).toBe('csrf-a')
  failure = 401
  await click('Refresh')
  expect(wrapper.find('input[type=password]').exists()).toBe(true)
  expect(auth.csrfToken).toBeNull()
  wrapper.unmount()
})

it('does not infer catalogue presentation from network failure', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  registerAuthStoreWithClient(auth)
  await auth.bootstrap()
  expect(auth.clientMode).toBeNull()
  expect(auth.ready).toBe(false)
})

it.each(['success', 'error'])('selects interactive catalogue Work, enforces query/reader boundaries, and fences retired project %s', async outcome => {
  const calls: { path: string; args?: Record<string, unknown> }[] = []
  let pending: ((value: Response) => void) | undefined
  let delay = false
  const taskRecord = (projectId: number, title: string) => ({
    id: projectId, project_id: projectId, tracker_id: projectId, key: 'same-key', title,
    goal: 'Owned work', description: 'Server task description', priority_key: 'p1', status: 'in-progress', board_column: 'in-progress',
    lane_key: 'implementation', owner: null, task_type: 'task', order_index: 0,
    source_kind: 'manual', source_json: null, definition_of_done_json: [], constraints_json: [], expected_outcomes_json: [],
    completion_evidence_json: null, context_json: null, metadata_json: null,
    created_by: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', started_at: null, completed_at: null,
    active_execution: null, agent_stats: null,
    ticket_summary: { total_count: 2, terminal_count: 1, blocked_count: 0, status_counts: { complete: 1, 'in-progress': 1 }, assignees: [], search_text: '' },
  })
  const ticketRecord = (projectId: number) => ({
    id: 101, project_id: projectId, tracker_id: projectId, task_id: projectId, task_key: 'same-key',
    parent_ticket_id: null, parent_ticket_key: null, run_plan_id: null, run_plan_step_id: null, run_id: null, agent_request_id: null,
    key: 'ticket-1', title: 'Inspectable ticket', goal: 'Ticket receipt goal', status: 'in-progress', kind: 'ticket',
    assignee: null, priority_key: 'p1', lane_key: 'implementation', order_index: 0,
    blocker_reason: null, outcome: null, effort: null, source_kind: 'manual', source_json: null,
    definition_of_done_json: [], constraints_json: [], expected_changes_json: [], allowed_paths_json: [],
    completion_evidence_json: null, context_json: null, metadata_json: null, created_by: null,
    claimed_at: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', started_at: null, completed_at: null,
    dependency_keys: [], blocked_by: [], reference_count: 0, link_count: 0,
  })
  const indexSnapshot = (projectId: number, title: string) => ({
    tracker: { id: projectId, project_id: projectId, rev: 1 }, projection: 'ui',
    tasks: [taskRecord(projectId, title)],
    tickets: [], dependencies: [], lanes: [], priorities: [], links: [], graph: null,
  })
  const fullSnapshot = (projectId: number, title: string) => ({
    tracker: { id: projectId, project_id: projectId, rev: 1 }, projection: 'full',
    tasks: [taskRecord(projectId, title)],
    tickets: [ticketRecord(projectId)], dependencies: [], lanes: [], priorities: [], links: [], graph: null,
  })
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    const args = init.body ? JSON.parse(String(init.body)).arguments : undefined
    calls.push({ path, args })
    if (path.startsWith('/api/v1/projects?')) return json({ items: [row(1, 'First'), row(2, 'Second')], next_cursor: null, total_estimate: 2 })
    if (path.endsWith('tracker.get/call')) {
      if (delay && args.project_id === 1) return new Promise<Response>(resolve => { pending = resolve })
      const title = args.project_id === 1 ? 'Alpha task' : 'Beta task'
      return json(args.task_key ? fullSnapshot(args.project_id, title) : indexSnapshot(args.project_id, title))
    }
    if (path.endsWith('tracker.taskActivity/call') || path.endsWith('tracker.taskResults/call')) {
      return json({ project_id: args.project_id, task_key: args.task_key, items: [], next_cursor: null, warnings: [], coverage: 'Recorded sources' })
    }
    if (path.endsWith('localRuntime.list/call')) return json({ items: [] })
    throw new Error(`Unexpected reader ${path}`)
  }))
  localStorage.setItem('stackos:work-board-filters:1', 'standalone sentinel')
  sessionStorage.setItem('stackos:work-map-task:1', 'private standalone task')
  const { wrapper, click, router } = await setup()
  try {
    expect(calls.filter(call => call.args)).toHaveLength(0)
    await click('First')
    expect(router.currentRoute.value.path).toBe('/projects/1/tasks')
    expect(wrapper.text()).toContain('Alpha task')
    expect(wrapper.text()).toContain('1/2')
    expect(wrapper.text()).toContain('New task')
    expect(wrapper.findAll('[data-reorder-handle]')).toHaveLength(1)
    expect(wrapper.findAll('[aria-label^="Change priority"]')).toHaveLength(1)
    expect(wrapper.findAll('[aria-label^="Open graph"]')).toHaveLength(0)
    await wrapper.get('[aria-label="Inspect task #1: Alpha task"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ detail: 'same-key' })
    const dialog = () => document.querySelector('[role="dialog"]')!
    expect(dialog().textContent).toContain('Server task description')
    expect(dialog().querySelector('[data-edit-content]')).not.toBeNull()
    expect(dialog().textContent).toContain('More details')
    expect(dialog().textContent).not.toContain('Task context')
    expect(dialog().textContent).not.toContain('View graph')
    expect(dialog().textContent).toContain('Connected delivery')
    await (dialog().querySelector('[aria-label="Task tickets"] button') as HTMLButtonElement).click()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ detail: 'same-key', ticket: 'ticket-1' })
    expect(dialog().textContent).toContain('Ticket receipt goal')
    await router.push('/projects/1/tasks?ticket=ticket-1'); await flushPromises()
    expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)
    await router.push('/projects/1/tasks'); await flushPromises()
    delay = true
    await click('Refresh')
    await click('Return to projects')
    await click('Second')
    expect(wrapper.text()).toContain('Beta task')
    pending!(outcome === 'success' ? json(indexSnapshot(1, 'Retired Alpha secret')) : json({ detail: 'Retired Alpha error' }, 503))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Retired Alpha secret')
    expect(wrapper.text()).not.toContain('Work is unavailable')
    expect(wrapper.text()).toContain('Beta task')
    const allowedPaths = new Set([
      '/api/v1/operations/tracker.get/call',
      '/api/v1/operations/tracker.taskActivity/call',
      '/api/v1/operations/tracker.taskResults/call',
      '/api/v1/operations/localRuntime.list/call',
    ])
    expect(calls.every(call => call.path.startsWith('/api/v1/projects?') || allowedPaths.has(call.path))).toBe(true)
    for (const call of calls.filter(call => call.path === '/api/v1/operations/tracker.get/call')) {
      expect(call.args).toEqual(call.args?.task_key ? {
        response_mode: 'raw', project_id: 1, task_key: 'same-key', task_index_only: false, include_graph: false,
        projection: 'full',
      } : {
        response_mode: 'raw', project_id: expect.any(Number), task_index_only: true, include_graph: false,
        projection: 'ui', metric_demand: { task_keys: expect.any(Array), ticket_keys: [] },
      })
    }
    expect(localStorage.getItem('stackos:work-board-filters:1')).toBe('standalone sentinel')
    expect(sessionStorage.getItem('stackos:work-map-task:1')).toBe('private standalone task')
    const auth = useAuthStore()
    auth.userId = 'b'
    auth.csrfToken = 'csrf-b'
    await flushPromises()
    expect(wrapper.text()).not.toContain('Beta task')
    expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
    localStorage.clear(); sessionStorage.clear()
  }
})

it('resets shared run abort state and discards retired runPlan.abort outcomes across account switch', async () => {
  let resolveAbort!: (value: Response) => void
  const abortPayloads: Record<string, unknown>[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (path.endsWith('runPlan.abort/call')) {
      abortPayloads.push(JSON.parse(String(init.body)).arguments)
      return new Promise<Response>(done => { resolveAbort = done })
    }
    return json({ items: [row(1, 'First')], next_cursor: null, total_estimate: 1 })
  }))
  const { auth, wrapper } = await setup()
  const runAbort = useRunAbort()
  const refresh = vi.fn()
  runAbort.show({ projectId: 1, runPlanId: 55, title: 'Workflow run', status: 'in-progress', automated: true }, refresh)
  const pendingAbort = runAbort.abort()
  await flushPromises()
  expect(abortPayloads).toEqual([{
    response_mode: 'raw',
    project_id: 1,
    run_plan_id: 55,
    reason: 'Aborted by operator.',
  }])
  expect(runAbort.open.value).toBe(true)
  expect(runAbort.pending.value).toBe(true)
  // Switching accounts invokes CatalogueRoot's auth.$subscribe -> runAbort.reset().
  auth.userId = 'b'
  auth.csrfToken = 'csrf-b'
  await flushPromises()
  expect(runAbort.open.value).toBe(false)
  expect(runAbort.selected.value).toBeNull()
  expect(runAbort.pending.value).toBe(false)
  resolveAbort(json({ data: { cancellation: { status: 'managed_stopped' } }, project_id: 1, run_id: null }))
  expect(await pendingAbort).toBe(false)
  expect(runAbort.outcome.value).toBeNull()
  expect(runAbort.error.value).toBeNull()
  expect(refresh).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('retires an open dirty task draft on account switch without blocking navigation', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const taskRecord = {
    id: 1, project_id: 1, tracker_id: 1, key: 'draft-task', title: 'Draft task',
    goal: 'Goal', description: 'Original', priority_key: 'p1', status: 'in-progress', board_column: 'in-progress',
    lane_key: 'implementation', owner: null, task_type: 'task', order_index: 0,
    source_kind: 'manual', source_json: null, definition_of_done_json: [], constraints_json: [], expected_outcomes_json: [],
    completion_evidence_json: null, context_json: null, metadata_json: null,
    created_by: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', started_at: null, completed_at: null,
    active_execution: null, agent_stats: null,
    ticket_summary: { total_count: 0, terminal_count: 0, blocked_count: 0, status_counts: {}, assignees: [], search_text: '' },
  }
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    const args = init.body ? JSON.parse(String(init.body)).arguments : undefined
    if (path.startsWith('/api/v1/projects?')) return json({ items: [row(1, 'First')], next_cursor: null, total_estimate: 1 })
    if (path.endsWith('tracker.get/call')) {
      return json({
        tracker: { id: 1, project_id: 1, rev: 1 }, projection: args.task_key ? 'full' : 'ui',
        tasks: [taskRecord], tickets: [], dependencies: [], lanes: [], priorities: [], links: [], graph: null,
      })
    }
    if (path.endsWith('tracker.taskActivity/call') || path.endsWith('tracker.taskResults/call')) {
      return json({ project_id: 1, task_key: 'draft-task', items: [], next_cursor: null, warnings: [], coverage: 'Recorded' })
    }
    if (path.endsWith('localRuntime.list/call')) return json({ items: [] })
    throw new Error(`Unexpected ${path}`)
  }))
  const { auth, router, wrapper, click } = await setup()
  await click('First')
  await wrapper.get('[aria-label="Inspect task #1: Draft task"]').trigger('click')
  await flushPromises()
  const editButton = document.querySelector('[data-edit-content]') as HTMLButtonElement
  editButton.click()
  await flushPromises()
  const editor = document.querySelector('[data-description-editor]') as HTMLTextAreaElement
  editor.value = 'Unsaved private draft'
  editor.dispatchEvent(new Event('input'))
  await flushPromises()
  auth.userId = 'b'
  auth.csrfToken = 'csrf-b'
  await flushPromises()
  expect(confirm).not.toHaveBeenCalled()
  expect(router.currentRoute.value.path).toBe('/')
  expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)
  confirm.mockRestore()
  wrapper.unmount()
})

it.each(['success', 'failure'] as const)(
  'fences in-flight task content save across account switch and unmount on late %s without follow-on tracker.get',
  async (outcome) => {
    let settleSave!: { resolve: (response: Response) => void; reject: (err: unknown) => void }
    const trackerGetArgsAfterSwitch: Array<Record<string, unknown>> = []
    let switched = false
    const taskRecord = {
      id: 1, project_id: 1, tracker_id: 1, key: 'save-task', title: 'Save task',
      goal: 'Goal', description: 'Original description', priority_key: 'p1', status: 'in-progress', board_column: 'in-progress',
      lane_key: 'implementation', owner: null, task_type: 'task', order_index: 0,
      source_kind: 'manual', source_json: null, definition_of_done_json: [], constraints_json: [], expected_outcomes_json: [],
      completion_evidence_json: null, context_json: null, metadata_json: null,
      created_by: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', started_at: null, completed_at: null,
      active_execution: null, agent_stats: null,
      ticket_summary: { total_count: 0, terminal_count: 0, blocked_count: 0, status_counts: {}, assignees: [], search_text: '' },
    }
    vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
      if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
      if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
      const args = init.body ? JSON.parse(String(init.body)).arguments : undefined
      if (path.startsWith('/api/v1/projects?')) return json({ items: [row(1, 'First')], next_cursor: null, total_estimate: 1 })
      if (path.endsWith('tracker.get/call')) {
        if (switched) trackerGetArgsAfterSwitch.push(args)
        return json({
          tracker: { id: 1, project_id: 1, rev: 1 }, projection: args.task_key ? 'full' : 'ui',
          tasks: [taskRecord], tickets: [], dependencies: [], lanes: [], priorities: [], links: [], graph: null,
        })
      }
      if (path.endsWith('tracker.taskActivity/call') || path.endsWith('tracker.taskResults/call')) {
        return json({ project_id: 1, task_key: 'save-task', items: [], next_cursor: null, warnings: [], coverage: 'Recorded' })
      }
      if (path.endsWith('localRuntime.list/call')) return json({ items: [] })
      if (path.endsWith('tracker.updateTaskContent/call')) {
        return new Promise<Response>((resolve, reject) => { settleSave = { resolve, reject } })
      }
      throw new Error(`Unexpected ${path}`)
    }))
    const { auth, router, wrapper, click } = await setup()
    try {
      await click('First')
      await wrapper.get('[aria-label="Inspect task #1: Save task"]').trigger('click')
      await flushPromises()
      ;(document.querySelector('[data-edit-content]') as HTMLButtonElement).click()
      await flushPromises()
      const editor = document.querySelector('[data-description-editor]') as HTMLTextAreaElement
      editor.value = 'Updated private description'
      editor.dispatchEvent(new Event('input'))
      await flushPromises()
      const saveButton = [...document.querySelectorAll('.ui-dialog__footer button')].find(
        (button) => button.textContent?.trim() === 'Save description',
      ) as HTMLButtonElement
      saveButton.click()
      await flushPromises()

      // Account switch triggers CatalogueRoot auth.$subscribe -> clearCatalogue + router.replace('/') + unmount TaskTrackerView.
      switched = true
      auth.userId = 'b'
      auth.csrfToken = 'csrf-b'
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/')
      expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)

      if (outcome === 'success') {
        settleSave.resolve(json({ data: { task: { ...taskRecord, description: 'Updated private description', updated_at: '2026-12-02T00:00:00Z' }, rev: 2, input: null, idempotency_key: 'k', request_sha256: 'h', replayed: false }, project_id: 1, run_id: null }))
      } else {
        settleSave.reject(new TypeError('Retired save network error'))
      }
      await flushPromises()
      expect(trackerGetArgsAfterSwitch).toEqual([])
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      expect(wrapper.text()).not.toContain('Updated private description')
      expect(wrapper.text()).not.toContain('Changes saved')
      expect(wrapper.text()).not.toContain('could not be confirmed')
    } finally {
      wrapper.unmount()
    }
  },
)

it.each(['account-success', 'account-error', 'logout-success', 'logout-error'])('retires pending Work across %s', async scenario => {
  let resolve!: (value: Response) => void
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (path.endsWith('logout')) return json({ status: 'signed_out' })
    if (path.endsWith('tracker.get/call')) return new Promise<Response>(done => { resolve = done })
    return json({ items: [row(1, 'First')], next_cursor: null, total_estimate: 1 })
  }))
  const { auth, wrapper, click, projects } = await setup()
  await click('First')
  expect(wrapper.text()).toContain('Loading work')
  if (scenario.startsWith('logout')) await click('Sign out')
  else { auth.userId = 'b'; auth.csrfToken = 'csrf-b' }
  resolve(scenario.endsWith('error') ? json({ detail: 'retired failure' }, 503)
    : json({ tracker: { project_id: 1, rev: 1 }, tasks: [{ project_id: 1, title: 'Retired private task' }] }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('Retired private task')
  expect(wrapper.text()).not.toContain('Work is unavailable')
  expect(projects.items).toEqual([])
  expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)
  wrapper.unmount()
})

it('mounts UiToast, wires desktop openAccount links, and keeps Sign in label stable while busy', async () => {
  let resolveLogin!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'signed_out' }, 401)
    if (path.endsWith('login')) return new Promise<Response>((resolve) => { resolveLogin = resolve })
    return json({ items: [], next_cursor: null, total_estimate: 0 })
  }))
  const openAccount = vi.fn(async () => {})
  ;(window as unknown as { stackosDesktop?: { openAccount: typeof openAccount } }).stackosDesktop = {
    openAccount,
  }
  const { wrapper } = await setup()
  try {
    // Mounted UiToast renders store notifications in CatalogueRoot.
    const toasts = useToastsStore()
    toasts.success('Desktop toast ready')
    await flushPromises()
    expect(wrapper.get('[aria-label="Notifications"]').text()).toContain('Desktop toast ready')

    // Register & Forgot-password links call window.stackosDesktop.openAccount.
    await wrapper.findAll('button').find((b) => b.text() === 'Forgot password?')!.trigger('click')
    await wrapper.findAll('button').find((b) => b.text() === 'Create an account')!.trigger('click')
    expect(openAccount).toHaveBeenNthCalledWith(1, 'recover')
    expect(openAccount).toHaveBeenNthCalledWith(2, 'register')

    // Sign in button keeps stable accessible label while loading (pattern:5).
    await wrapper.get('#catalogue-email').setValue('operator@example.test')
    await wrapper.get('#catalogue-password').setValue('secret-password')
    const submitBtn = () => wrapper.get('button[type="submit"]')
    expect(submitBtn().text()).toBe('Sign in')
    await wrapper.get('form').trigger('submit')
    expect(submitBtn().text()).toBe('Sign in')
    expect(submitBtn().attributes('aria-busy')).toBe('true')
    expect(wrapper.text()).not.toContain('Signing in…')
    resolveLogin(json({ detail: { code: 'sign_in_failed_or_email_unverified' } }, 401))
    await flushPromises()
  } finally {
    delete (window as unknown as { stackosDesktop?: unknown }).stackosDesktop
    wrapper.unmount()
  }
})
