import { afterEach, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from './App.vue'
import appRouter from './router'
import ProjectSwitcher from './components/ProjectSwitcher.vue'
import ProjectPageHeader from './components/domain/ProjectPageHeader.vue'
import { useProjectsStore } from './stores/projects'
import { portfolioFixture } from './views/home/overviewFixtures'

enableAutoUnmount(afterEach)
afterEach(() => { vi.unstubAllGlobals() })
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })

async function setup() {
  const pinia = createPinia()
  const projects = useProjectsStore(pinia)
  const rows = [1, 2, 3].map(id => ({
    ...portfolioFixture({ id, name: 'Project ' + id, slug: 'p-' + id, is_active: id !== 3 }),
    order_index: id, niche: null, locale: 'en-US', schedule_json: null,
  }))
  const facts = rows.map(row => portfolioFixture({ ...row, latest_task: null, ticket_count: row.id * 10 }))
  const reads = vi.fn(async (): Promise<Response> => json({ items: [...facts].reverse(), next_cursor: null, total_estimate: 3 }))
  const move = vi.fn(async (args: { project_id: number }) => {
    rows[0].order_index = 2
    rows[1].order_index = 1
    return json({ data: rows.find(row => row.id === args.project_id) })
  })
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (/^\/api\/v1\/plugins\?project_id=[123]&compact=true$/.test(input)) return json([])
    if (input.startsWith('/api/v1/projects?')) return json({ items: rows, next_cursor: null, total_estimate: 3 })
    if (input.endsWith('/project.portfolio/call')) return reads()
    if (input.endsWith('/project.move/call')) return move(JSON.parse(String(init?.body)).arguments)
    throw new Error('Unexpected read ' + input)
  }))
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes.map(row =>
    row.path === '/projects/:id' ? { path: row.path, component: { template: '<p>Home</p>' } } : row) })
  await router.push('/?view=projects')
  const app = mount(App, { attachTo: document.body, global: { plugins: [pinia, router], stubs: { DesktopUpdatePrompt: true } } })
  await flushPromises()
  const main = app.get('main')
  const order = () => main.findAll('[data-reorder-key]').map(row => row.attributes('data-reorder-key'))
  return { app, projects, reads, move, main, order, router }
}

it('joins facts by ID, reorders through the catalog and updates the picker without selection', async () => {
  const { app, main, projects, move, order, router } = await setup()
  expect(order()).toEqual(['1', '2'])
  expect(main.get('[data-reorder-key="1"] a[href="/projects/1/tasks"]').text()).toContain('10')
  const down = main.get('[aria-label="Move Project 1 down"]')
  ;(down.element as HTMLElement).focus()
  await down.trigger('click')
  await flushPromises()
  expect(move).toHaveBeenCalledWith({ response_mode: 'raw', project_id: 1, anchor_id: 2, scope: 'catalog', placement: 'after' })
  expect(order()).toEqual(['2', '1'])
  expect(document.activeElement?.closest('[data-reorder-key]')?.getAttribute('data-reorder-key')).toBe('1')
  expect(projects.activeProjectId).toBe(1)
  expect(router.currentRoute.value.fullPath).toBe('/?view=projects')
  const selector = app.getComponent(ProjectSwitcher)
  await selector.get('button').trigger('click')
  await flushPromises()
  expect(selector.findAll('[data-project-select]').map(row => row.attributes('data-project-select'))).toEqual(order())
  await selector.get('button').trigger('click')
  await main.get('input[type=search]').setValue('p-2')
  expect(order()).toEqual(['2'])
  expect(main.find('[draggable=true]').exists()).toBe(false)
  await main.get('a[href="/projects/2"]').trigger('keydown', { altKey: true, key: 'ArrowDown' })
  expect(move).toHaveBeenCalledTimes(1)
  expect(app.get('.rail-about a').attributes('aria-current')).toBe('page')
})

it('names ticket links with visible spaces before every count', async () => {
  const { main } = await setup()
  const links = main.findAll('[data-reorder-key="1"] a.count')
  expect(links.length).toBeGreaterThan(1)
  for (const link of links) {
    expect(link.attributes('aria-label')).toContain(link.element.textContent!.trim())
  }
})

it('restores only the originating directory visit, its filters, scroll position and chosen link', async () => {
  const { main, router, order } = await setup()
  const scroll = vi.fn()
  vi.stubGlobal('scrollTo', scroll)
  vi.stubGlobal('scrollY', 328)
  const search = () => main.get<HTMLInputElement>('input[aria-label="Search projects"]')
  const link = () => main.get('a[href="/projects/2"]')
  await search().setValue('p-2')
  await link().trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/projects/2')
  expect(scroll).toHaveBeenLastCalledWith(0, 0)
  router.back()
  await flushPromises()
  expect(search().element.value).toBe('p-2')
  expect(order()).toEqual(['2'])
  expect(document.activeElement).toBe(link().element)
  expect(scroll).toHaveBeenLastCalledWith(0, 328)
  await router.push('/projects/1')
  await router.push('/?view=projects')
  await flushPromises()
  expect(search().element.value).toBe('')
})

it('hydrates the routed project past the initial 50, then refuses an overlapping final catalog page', async () => {
  const pinia = createPinia()
  const projects = useProjectsStore(pinia)
  const rows = Array.from({ length: 51 }, (_, i) => ({
    ...portfolioFixture({ id: i + 1, name: 'Named ' + (i + 1), slug: 'p-' + (i + 1), is_active: i !== 48 }),
    order_index: i + 1, niche: null, locale: 'en-US', schedule_json: null,
  }))
  let overlap = false
  const reads = vi.fn(async (path: string) => {
    if (path === '/api/v1/health') return json({ db_status: 'ok' })
    if (path === '/api/v1/plugins?project_id=51&compact=true') return json([])
    if (!path.includes('/api/v1/projects?')) throw new Error('Unexpected read ' + path)
    return path.includes('after=50')
      ? json({ items: [rows[overlap ? 48 : 50]], total_estimate: 51, next_cursor: null })
      : json({ items: rows.slice(0, 50), total_estimate: 51, next_cursor: 50 })
  })
  vi.stubGlobal('fetch', reads)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects/:id/tasks', component: {
      components: { ProjectPageHeader }, template: '<ProjectPageHeader :project-id="51" title="Work" />',
    } },
  ] })
  await router.push('/projects/51/tasks')
  await projects.refresh()
  const app = mount(App, { attachTo: document.body, global: { plugins: [pinia, router], stubs: { DesktopUpdatePrompt: true } } })
  await flushPromises()
  expect(app.get('.project-choose').text()).toContain('Named 51')
  expect(reads.mock.calls.map(([url]) => url).sort()).toEqual([
    '/api/v1/health',
    '/api/v1/plugins?project_id=51&compact=true',
    '/api/v1/projects?limit=50',
    '/api/v1/projects?limit=50&after=50',
  ])
  overlap = true
  await app.get('.project-choose').trigger('click')
  await flushPromises()
  expect(projects.catalogComplete).toBe(false)
  expect(projects.error).toBeTruthy()
  expect(app.findAll('[draggable=true]')).toHaveLength(0)
  expect(app.get('.project-choose').text()).toContain('Named 51')
})

it('retains same-scope data on refresh failure, clears it on denial and blocks incomplete order', async () => {
  const { main, reads, order } = await setup()
  const refresh = main.get('[aria-label="Refresh projects"]')
  let finish!: (response: Response) => void
  reads.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await refresh.trigger('click')
  expect(order()).toEqual(['1', '2'])
  expect(main.text()).toContain('Refreshing projects')
  expect(main.find('[draggable=true]').exists()).toBe(false)
  finish(json({ detail: 'Unavailable' }, 503))
  await flushPromises()
  expect(order()).toEqual(['1', '2'])
  expect(main.get('[role=alert]').text()).toContain('Unavailable')
  expect(main.find('[draggable=true]').exists()).toBe(false)
  reads.mockResolvedValueOnce(json({ detail: 'Denied' }, 403))
  await main.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(main.text()).not.toContain('10')
  expect(main.find('[draggable=true]').exists()).toBe(false)
  await main.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(main.findAll('[draggable=true]')).toHaveLength(2)
})
