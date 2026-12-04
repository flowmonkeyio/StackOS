import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import CatalogueRoot from './CatalogueRoot.vue'
import { useAuthStore, registerAuthStoreWithClient } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import { clearAuthStore } from '@/lib/client'
import { createMemoryHistory, createRouter } from 'vue-router'
import TaskTrackerView from '@/views/TaskTrackerView.vue'
import SchedulesTab from '@/views/project-detail/SchedulesTab.vue'

afterEach(() => { vi.unstubAllGlobals(); clearAuthStore(); document.body.innerHTML = '' })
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

it.each(['success', 'error'])('selects the real read-only Work composition and fences retired project %s', async outcome => {
  const calls: { path: string; args?: Record<string, unknown> }[] = []
  let pending: ((value: Response) => void) | undefined
  let delay = false
  const snapshot = (projectId: number, title: string) => ({
    tracker: { id: projectId, project_id: projectId, rev: 1 }, projection: 'ui',
    tasks: [{ id: projectId, project_id: projectId, tracker_id: projectId, key: 'same-key', title,
      goal: 'Owned work', description: 'Server task description', priority_key: 'p1', status: 'in-progress', board_column: 'in-progress',
      order_index: 0, source_kind: 'manual', metadata_json: null, active_execution: null,
      agent_stats: null, ticket_summary: { total_count: 2, terminal_count: 1, blocked_count: 0, status_counts: { complete: 1, 'in-progress': 1 }, assignees: [], search_text: '' } }],
    tickets: [], dependencies: [], lanes: [], priorities: [], links: [], graph: null,
  })
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    const args = init.body ? JSON.parse(String(init.body)).arguments : undefined
    calls.push({ path, args })
    if (path.startsWith('/api/v1/projects?')) return json({ items: [row(1, 'First'), row(2, 'Second')], next_cursor: null, total_estimate: 2 })
    if (path.endsWith('tracker.get/call')) {
      if (delay && args.project_id === 1) return new Promise<Response>(resolve => { pending = resolve })
      return json(snapshot(args.project_id, args.project_id === 1 ? 'Alpha task' : 'Beta task'))
    }
    throw new Error(`Unexpected reader ${path}`)
  }))
  localStorage.setItem('stackos:work-board-filters:1', 'standalone sentinel')
  sessionStorage.setItem('stackos:work-map-task:1', 'private standalone task')
  const { wrapper, click, router } = await setup()
  expect(calls.filter(call => call.args)).toHaveLength(0)
  await click('First')
  expect(router.currentRoute.value.path).toBe('/projects/1/tasks')
  expect(wrapper.text()).toContain('Alpha task')
  expect(wrapper.text()).toContain('1/2')
  expect(wrapper.text()).toContain('Read-only snapshot')
  expect(wrapper.findAll('[data-reorder-handle], [aria-label^="Change priority"], [aria-label^="Open graph"]')).toHaveLength(0)
  expect(wrapper.text()).not.toContain('Task details')
  await wrapper.get('[aria-label="Inspect task #1: Alpha task"]').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ detail: 'same-key' })
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Owned work')
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Server task description')
  expect(document.querySelector('[role="dialog"]')?.textContent).not.toContain('More details')
  await router.push('/projects/1/tasks'); await flushPromises()
  delay = true
  await click('Refresh')
  await click('Return to projects')
  await click('Second')
  expect(wrapper.text()).toContain('Beta task')
  pending!(outcome === 'success' ? json(snapshot(1, 'Retired Alpha secret')) : json({ detail: 'Retired Alpha error' }, 503))
  await flushPromises()
  expect(wrapper.text()).not.toContain('Retired Alpha secret')
  expect(wrapper.text()).not.toContain('Work is unavailable')
  expect(wrapper.text()).toContain('Beta task')
  expect(calls.every(call => call.path.startsWith('/api/v1/projects?') || call.path === '/api/v1/operations/tracker.get/call')).toBe(true)
  for (const call of calls.filter(call => call.args)) expect(call.args).toEqual(call.args?.task_key ? {
    response_mode: 'raw', project_id: 1, task_key: 'same-key', task_index_only: false, include_graph: false,
    projection: 'ui', metric_demand: { task_keys: [], ticket_keys: [] },
  } : {
    response_mode: 'raw', project_id: expect.any(Number), task_index_only: true, include_graph: false,
    projection: 'ui', metric_demand: { task_keys: expect.any(Array), ticket_keys: [] },
  })
  expect(localStorage.getItem('stackos:work-board-filters:1')).toBe('standalone sentinel')
  expect(sessionStorage.getItem('stackos:work-map-task:1')).toBe('private standalone task')
  const auth = useAuthStore()
  auth.userId = 'b'
  auth.csrfToken = 'csrf-b'
  await flushPromises()
  expect(wrapper.text()).not.toContain('Beta task')
  expect(wrapper.find('[aria-label="Project work"]').exists()).toBe(false)
  wrapper.unmount()
  localStorage.clear(); sessionStorage.clear()
})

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
