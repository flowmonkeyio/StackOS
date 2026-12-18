import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, nextTick, onMounted } from 'vue'
import { createMemoryHistory, createRouter, useRoute } from 'vue-router'

import { PatternSummarySource, TaskDeliveryStateOutStatus, TrackerItemStatus, type SchemaPatternPage } from '@/api'
import { activeTaskFixture, activeTasksFixture } from './views/home/activeTaskFixtures'
import { withDialogHistory } from './lib/dialogHistory'
import { useActiveTasks } from './composables/useActiveTasks'
import { plugin } from './views/plugin-domain/testSupport'
import App from './App.vue'
import PatternsView from './views/PatternsView.vue'
import { useProjectsStore, type Project } from '@/stores/projects'

const ORIG_FETCH = globalThis.fetch

describe('App', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    globalThis.fetch = vi.fn(async () => json([])) as typeof fetch
  })

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  async function tools(mountFeed = false, firstCatalog?: Promise<Response>) {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'Primary')]
    projects.catalogComplete = true
    let feed!: ReturnType<typeof useActiveTasks>
    const router = createRouter({
      history: withDialogHistory(createMemoryHistory()),
      routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } },
        { path: '/projects/:id/tasks', component: {
          setup() { if (mountFeed) feed = useActiveTasks(null) },
          template: '<div />',
        } }],
    })
    await router.push('/projects/1/tasks')
    const reads = vi.fn(async (input: string) => {
      if (input.includes('tracker.activeTasksAll')) return json(activeTasksFixture(null, [
        activeTaskFixture(),
        activeTaskFixture({ id: 2, key: 'held', title: 'Paused work', delivery: {
          status: TaskDeliveryStateOutStatus.stopped, reason: 'Review failed', stop_context: null, ticketKey: 'child',
        } }),
        activeTaskFixture({ id: 3, key: 'retry', title: 'Retry export', status: TrackerItemStatus.failed, delivery: null }),
      ]))
      if (input.endsWith('/health')) return json({ version: '3', db_status: 'ok' })
      if (input.includes('/plugins?')) return json([])
      throw new Error('Unexpected request ' + input)
    })
    if (firstCatalog) reads.mockResolvedValueOnce(json({ version: '3', db_status: 'ok' })).mockImplementationOnce(() => firstCatalog)
    globalThis.fetch = reads as typeof fetch
    const wrapper = mount(App, { attachTo: document.body, global: { plugins: [router], stubs: { DesktopUpdatePrompt: true } } })
    await flushPromises()
    const dialog = () => new DOMWrapper(document.querySelector<HTMLElement>('[role=dialog]')!)
    return { wrapper, router, reads, dialog, feed }
  }

  it('keeps system appearance live until an explicit choice, then updates the native frame for clicks and shortcuts', async () => {
    const appearance = Object.assign(new EventTarget(), { matches: false })
    vi.stubGlobal('matchMedia', (query: string) => query.includes('prefers-color-scheme')
      ? appearance : Object.assign(new EventTarget(), { matches: false }))
    const setTheme = vi.fn().mockResolvedValue(true)
    vi.stubGlobal('stackosDesktop', { status: vi.fn(), setTheme })
    localStorage.removeItem('cs:theme')
    const { wrapper } = await tools()
    const root = document.documentElement
    try {
      expect(setTheme).toHaveBeenLastCalledWith('system')
      expect(root.dataset.theme).toBe('light')
      appearance.matches = true
      appearance.dispatchEvent(new Event('change'))
      expect(root.dataset.theme).toBe('dark')
      expect(localStorage.getItem('cs:theme')).toBeNull()
      expect(setTheme).toHaveBeenCalledTimes(1)
      await wrapper.get('[aria-label="Switch to light theme"]').trigger('click')
      expect(root.dataset.theme).toBe('light')
      expect(setTheme).toHaveBeenLastCalledWith('light')
      appearance.dispatchEvent(new Event('change'))
      expect(root.dataset.theme).toBe('light')
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'L', metaKey: true, shiftKey: true }))
      expect(setTheme).toHaveBeenLastCalledWith('dark')
      expect(root.dataset.theme).toBe('dark')
      expect(localStorage.getItem('cs:theme')).toBe('dark')
    } finally {
      wrapper.unmount()
      localStorage.removeItem('cs:theme')
      root.classList.remove('dark')
      delete root.dataset.theme
      root.style.colorScheme = ''
    }
  })

  it('applies the saved light preference to the native frame even on a dark Mac', async () => {
    const appearance = Object.assign(new EventTarget(), { matches: true })
    vi.stubGlobal('matchMedia', () => appearance)
    const setTheme = vi.fn().mockResolvedValue(true)
    vi.stubGlobal('stackosDesktop', { status: vi.fn(), setTheme })
    localStorage.setItem('cs:theme', 'light')
    const { wrapper } = await tools()
    try {
      expect(setTheme).toHaveBeenCalledWith('light')
      expect(document.documentElement.dataset.theme).toBe('light')
    } finally {
      wrapper.unmount()
      localStorage.removeItem('cs:theme')
    }
  })

  it('removes refused results from all global readers, late replies and subsequent tool visits', async () => {
    const { wrapper, router, reads, dialog, feed } = await tools(true)
    const open = async (label: string) => {
      await wrapper.get('[aria-label="' + label + '"]').trigger('click')
      await flushPromises()
    }
    const fail = (status: number) => new Response(JSON.stringify({ detail: 'Task read failed' }),
      { status, headers: { 'Content-Type': 'application/json' } })
    try {
      await open('Search StackOS')
      expect(dialog().text()).toContain('Paused work')
      router.back()
      await flushPromises()
      reads.mockResolvedValueOnce(fail(503))
      await open('Needs attention')
      expect(dialog().text()).toContain('Paused work')
      router.back()
      await flushPromises()
      let finish!: (response: Response) => void
      reads.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      const pending = feed.refresh()
      reads.mockResolvedValueOnce(fail(403))
      await open('Search StackOS')
      expect(dialog().get('[role=alert]').text()).toContain('Task read failed')
      expect(dialog().text()).not.toContain('Paused work')
      expect(feed.items.value).toEqual([])
      finish(json(activeTasksFixture()))
      await pending
      expect(feed.asOf.value).toBeNull()
      expect(feed.items.value).toEqual([])
      router.back()
      await flushPromises()
      reads.mockResolvedValueOnce(fail(503))
      await open('Needs attention')
      expect(dialog().text()).not.toContain('Paused work')
      await dialog().get('[role=alert] button').trigger('click')
      await flushPromises()
      expect(dialog().text()).toContain('Paused work')
    } finally { wrapper.unmount() }
  })

  it('retires pending plugin links across committed switches even when the rail is collapsed', async () => {
    let finish!: (response: Response) => void
    const { wrapper, router, reads } = await tools(false, new Promise(resolve => { finish = resolve }))
    try {
      const expand = wrapper.get('button[aria-controls="enabled-plugins"]')
      expect(expand.attributes('aria-expanded')).toBe('true')
      expect(wrapper.text()).toContain('Loading enabled plugins')
      await expand.trigger('click')
      expect(expand.attributes('aria-expanded')).toBe('false')
      await router.push('/projects/2/tasks')
      finish(json([plugin()]))
      await flushPromises()
      await router.push('/projects/1/tasks')
      expect(reads.mock.calls.map(([url]) => url)).toEqual(['/api/v1/health', '/api/v1/plugins?project_id=1&compact=true'])
      reads.mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'No access' }), {
        status: 403, headers: { 'Content-Type': 'application/json' },
      }))
      await expand.trigger('click')
      await flushPromises()
      expect(wrapper.get('#enabled-plugins').text()).toContain('No access')
      expect(wrapper.find('a[href="/projects/1/plugins/engineering"]').exists()).toBe(false)
      expect(reads).toHaveBeenCalledTimes(3)
    } finally { wrapper.unmount() }
  })

  it('skips to main without a fragment visit and restores its active control after Search and Help', async () => {
    const { wrapper, router, dialog } = await tools()
    const origin = '/accounts?tab=services#settings'
    router.addRoute({ path: '/accounts', component: { template: '<button>Refresh</button>' } })
    try {
      await router.push(origin)
      await flushPromises()
      const skip = wrapper.get<HTMLAnchorElement>('a[href="#cs-main"]').element
      const main = wrapper.get<HTMLElement>('#cs-main').element
      main.scrollIntoView = vi.fn()
      skip.focus()
      const click = new MouseEvent('click', { bubbles: true, cancelable: true })
      skip.dispatchEvent(click)
      expect(click.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(main)
      expect(main.scrollIntoView).toHaveBeenCalledOnce()
      const refresh = main.querySelector('button')!
      refresh.focus()
      for (const shortcut of [{ key: 'k', metaKey: true }, { key: '?' }]) {
        refresh.dispatchEvent(new KeyboardEvent('keydown', { ...shortcut, bubbles: true }))
        await flushPromises()
        expect(dialog().element.contains(document.activeElement)).toBe(true)
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        await flushPromises()
        expect(document.activeElement).toBe(refresh)
        expect(router.currentRoute.value.fullPath).toBe(origin)
      }
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/projects/1/tasks')
    } finally { wrapper.unmount() }
  })

  it('opens a matching task with the keyboard without changing the rail or leaving a duplicate history visit', async () => {
    const { wrapper, router, reads, dialog } = await tools()
    try {
      expect(reads.mock.calls.map(([url]) => url)).toEqual(['/api/v1/health', '/api/v1/plugins?project_id=1&compact=true'])
      window.dispatchEvent(new KeyboardEvent('keydown', { ctrlKey: true, key: 'k' }))
      await flushPromises()
      const field = dialog().get('input[type=search]')
      expect(dialog().get('header').find('input').exists()).toBe(false)
      expect(document.getElementById(dialog().attributes('aria-labelledby')!)?.textContent).toBe('Search StackOS')
      await field.setValue('Retry export')
      expect(dialog().get('[role=option]').text()).toContain('Retry export')
      await field.setValue('active-work')
      expect(dialog().get('[role=option]').text()).toContain('Prepare delivery')
      expect(wrapper.get('[aria-controls="enabled-plugins"]').attributes('aria-expanded')).toBe('true')
      await field.trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/projects/1/tasks?view=graph&task=active-work')
      expect(document.querySelector('[role=dialog]')).toBeNull()
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/projects/1/tasks')
      await router.push('/projects/2/tasks')
      await flushPromises()
      expect(reads.mock.calls.filter(([url]) => url.includes('/plugins?')).map(([url]) => url))
        .toEqual([expect.stringContaining('project_id=1'), expect.stringContaining('project_id=2')])
    } finally { wrapper.unmount() }
  })

  it('shows stopped work, keeps the drawer independent, and reads health when switching from Help', async () => {
    vi.stubGlobal('innerWidth', 390)
    const { wrapper, router, reads, dialog } = await tools()
    try {
      await wrapper.get('[aria-label="Needs attention"]').trigger('click')
      await flushPromises()
      expect(dialog().text()).toContain('Review failed')
      expect(dialog().text()).not.toContain('Prepare delivery')
      expect(dialog().text()).not.toContain('Retry export')
      router.back()
      await flushPromises()
      await wrapper.get('.mobile-toggle').trigger('click')
      await dialog().get('input[type=search]').setValue('tasks')
      expect(wrapper.get('[aria-controls="enabled-plugins"]').attributes('aria-expanded')).toBe('false')
      router.back()
      await flushPromises()
      await wrapper.get('[aria-label="Help"]').trigger('click')
      expect(reads.mock.calls.some(([url]) => url.endsWith('/health'))).toBe(false)
      await dialog().findAll('button').find(b => b.text() === 'Local service')!.trigger('click')
      await flushPromises()
      expect(dialog().text()).toContain('Running')
      expect(dialog().find('a[href="/#local-service"]').exists()).toBe(false)
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/projects/1/tasks')
      expect(document.querySelector('[role=dialog]')).toBeNull()
      await wrapper.get('.mobile-toggle').trigger('click')
      await dialog().findAll('button').find(b => b.text() === 'Local service')!.trigger('click')
      await flushPromises()
      expect(dialog().text()).toContain('Running')
      expect(document.querySelectorAll('[role=dialog]')).toHaveLength(1)
    } finally { wrapper.unmount() }
  })

  it('opens a local service deep link on first load and in-app navigation without a second panel', async () => {
    const router = createRouter({ history: withDialogHistory(createMemoryHistory()), routes: [
      { path: '/', component: { template: '<div />' } },
    ] })
    await router.push('/#local-service')
    const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    vi.mocked(fetch).mockImplementation(async () => json({ version: '3.0.0', db_status: 'ok' }))
    const wrapper = mount(App, { attachTo: document.body, global: { plugins: [router], stubs: { DesktopUpdatePrompt: true } } })
    try {
      for (let visit = 0; visit < 2; visit++) {
        if (visit) await router.push('/#local-service')
        await flushPromises()
        expect(document.querySelectorAll('[role=dialog]')).toHaveLength(1)
        expect(document.querySelector('[role=dialog]')?.textContent).toContain('Local service')
        expect(scroll).not.toHaveBeenCalled()
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        await flushPromises()
        expect(document.querySelector('[role=dialog]')).toBeNull()
        expect(router.currentRoute.value.fullPath).toBe('/')
      }
    } finally { wrapper.unmount() }
  })

  it('loads enabled links on desktop and retries a denied initial read into a real empty list', async () => {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'StackOS Local')]
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/finance', component: { template: '<div />' } }],
    })
    await router.push('/projects/1/finance')
    let finish!: (response: Response) => void
    vi.mocked(fetch).mockResolvedValueOnce(json({ db_status: 'ok' })).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mount(App, { global: { plugins: [router], stubs: { DesktopUpdatePrompt: true } } })
    await flushPromises()
    try {
      expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual(['/api/v1/health', '/api/v1/plugins?project_id=1&compact=true'])
      const expand = wrapper.get('[aria-controls="enabled-plugins"]')
      expect(expand.attributes('aria-expanded')).toBe('true')
      expect(wrapper.text()).toContain('Loading enabled plugins')
      finish(new Response(JSON.stringify({ detail: 'Denied' }), { status: 403, headers: { 'Content-Type': 'application/json' } }))
      await flushPromises()
      expect(wrapper.get('#enabled-plugins [role=alert]').text()).toContain('Denied')
      await wrapper.get('#enabled-plugins button').trigger('click')
      await flushPromises()
      expect(wrapper.get('#enabled-plugins').text()).toContain('No enabled plugin pages')
      expect(fetch).toHaveBeenCalledTimes(3)
    } finally { wrapper.unmount() }
  })

  it('waits for a desktop rail or mobile search, and retains the desktop choice after resizing', async () => {
    vi.stubGlobal('innerWidth', 390)
    const { wrapper, router, reads, dialog } = await tools()
    const resize = async (width: number) => {
      vi.stubGlobal('innerWidth', width)
      window.dispatchEvent(new Event('resize'))
      await flushPromises()
    }
    try {
      expect(reads).not.toHaveBeenCalled()
      await wrapper.get('.mobile-toggle').trigger('click')
      expect(dialog().get('[aria-controls="mobile-enabled-plugins"]').attributes('aria-expanded')).toBe('false')
      expect(reads).not.toHaveBeenCalled()
      reads.mockResolvedValueOnce(json([plugin()]))
      await dialog().get('input[type=search]').setValue('Engineering')
      await flushPromises()
      expect(dialog().find('a[href="/projects/1/plugins/engineering"]').exists()).toBe(true)
      router.back()
      await flushPromises()
      await resize(960)
      const toggle = wrapper.get('[aria-controls="enabled-plugins"]')
      expect(toggle.attributes('aria-expanded')).toBe('true')
      expect(reads.mock.calls.map(([url]) => url)).toEqual(['/api/v1/plugins?project_id=1&compact=true', '/api/v1/health'])
      await toggle.trigger('click')
      await resize(390)
      await router.push('/projects/2/tasks')
      await resize(1140)
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(reads).toHaveBeenCalledTimes(3)
      expect(reads.mock.calls[2]![0]).toBe('/api/v1/health')
      await toggle.trigger('click')
      await flushPromises()
      expect(reads).toHaveBeenCalledTimes(4)
      expect(reads.mock.calls[3]![0]).toContain('project_id=2')
    } finally { wrapper.unmount() }
  })

  it('starts one visible read when a global route receives its first selected project late', async () => {
    const projects = useProjectsStore()
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/accounts', component: { template: '<div />' } }] })
    await router.push('/accounts')
    const wrapper = mount(App, { global: { plugins: [router], stubs: { DesktopUpdatePrompt: true } } })
    try {
      expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual(['/api/v1/health'])
      vi.mocked(fetch).mockResolvedValueOnce(json([plugin()]))
      projects.items = [projectFixture(1, 'First')]
      projects.setActiveProjectId(1)
      await flushPromises()
      expect(wrapper.find('a[href="/projects/1/plugins/engineering"]').exists()).toBe(true)
      expect(fetch).toHaveBeenCalledTimes(2)
    } finally { wrapper.unmount() }
  })

  it('closes the mobile navigation drawer on Escape', async () => {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'StackOS Local')]
    projects.activeProjectId = 1

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/overview', component: { template: '<div />' } }],
    })
    await router.push('/projects/1/overview')
    await router.isReady()

    const wrapper = mount(App, {
      global: {
        plugins: [router],
        stubs: {
          PluginNavRenderer: { template: '<nav />' },
          ProjectSwitcher: { template: '<div />' },
        },
      },
    })
    await flushPromises()

    const pages = wrapper.get('.mobile-toggle')
    expect(pages.attributes('aria-expanded')).toBe('false')

    await pages.trigger('click')
    expect(pages.attributes('aria-expanded')).toBe('true')
    expect(document.querySelector('[role=dialog] h2')?.textContent).toContain('StackOS Local · Project pages')

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()

    expect(pages.attributes('aria-expanded')).toBe('false')
    expect(document.querySelector('[role=dialog]')).toBeNull()
    wrapper.unmount()
  })

  it('shows navigation for the selected project while the user is on StackOS home', async () => {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'StackOS Local')]
    projects.activeProjectId = 1

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>StackOS home</div>' } }],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(App, {
      global: {
        plugins: [router],
        stubs: {
          PluginNavRenderer: {
            props: ['sections'],
            template: '<nav data-test="project-navigation">{{ sections.length }}</nav>',
          },
          ProjectSwitcher: { template: '<div>StackOS Local</div>' },
        },
      },
    })
    await flushPromises()

    const brand = wrapper.get('a[aria-label="StackOS overview"]')
    expect(brand.attributes('href')).toBe('/')
    expect(brand.get('img').attributes()).toMatchObject({ src: '/src/assets/stackos-icon.png', alt: '' })
    expect(wrapper.get('[data-test="project-navigation"]').text()).not.toBe('0')
    expect(wrapper.get('.rail-about a').attributes('aria-current')).toBeUndefined()
    expect(wrapper.text()).not.toContain('Open a project to see its operating navigation')
    wrapper.unmount()
  })

  it('keeps the current project surface and remounts it under the selected scope', async () => {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'Alpha'), projectFixture(2, 'Beta')]
    projects.activeProjectId = 1
    const mountedProjectIds: number[] = []
    const ProjectProbe = defineComponent({
      setup() {
        const route = useRoute()
        const projectId = Number.parseInt(String(route.params.id), 10)
        onMounted(() => mountedProjectIds.push(projectId))
        return { projectId }
      },
      template: '<h1>Connections {{ projectId }}</h1>',
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: '/projects/:id/connections',
          name: 'project-connections',
          component: ProjectProbe,
        },
      ],
    })
    await router.push('/projects/1/connections?section=bots&provider_key=telegram')
    await router.isReady()

    const wrapper = mount(App, {
      global: {
        plugins: [router],
        stubs: {
          DesktopUpdatePrompt: true,
          PluginNavRenderer: { template: '<nav />' },
          ProjectSwitcher: {
            emits: ['select'],
            template:
              '<button data-test="switch-project" @click="$emit(\'select\', 2)">Beta</button>',
          },
        },
      },
    })
    await flushPromises()
    await wrapper.get('[data-test="switch-project"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/projects/2/connections?section=bots')
    expect(projects.activeProjectId).toBe(2)
    expect(mountedProjectIds).toEqual([1, 2])
    expect(wrapper.get('h1').text()).toBe('Connections 2')
  })

  it('retains the same global Patterns collection and filters when the selected project changes', async () => {
    const projects = useProjectsStore()
    projects.items = [projectFixture(1, 'Alpha'), projectFixture(2, 'Beta')]
    projects.activeProjectId = 1
    const patterns: SchemaPatternPage = {
      items: [{ id: 1, pattern_ref: 'pattern:1', key: 'synthetic', title: 'Shared example', summary: 'All projects', source: PatternSummarySource.custom, source_label: 'Custom', tags: [], revision: 1, etag: '1:1', created_at: '2026-11-12T00:00:00Z', updated_at: '2026-11-12T00:00:00Z' }],
      next_cursor: null, total_estimate: 1, catalog_total: 1,
    }
    globalThis.fetch = vi.fn(async (url: string | URL | Request) => String(url).includes('/operations/pattern.list/')
      ? json(patterns)
      : json([])) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/patterns/:patternId?', component: PatternsView }] })
    await router.push('/patterns')
    const wrapper = mount(App, { global: { plugins: [router], stubs: {
      DesktopUpdatePrompt: true,
      PluginNavRenderer: { template: '<nav />' },
      ProjectSwitcher: { emits: ['select'], template: '<button data-test="switch-project" @click="$emit(\'select\', 2)">Beta</button>' },
    } } })
    await flushPromises()
    await wrapper.get('input[type="search"]').setValue('specific')
    await flushPromises()
    await wrapper.get('[data-test="switch-project"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/patterns')
    expect(projects.activeProjectId).toBe(2)
    expect((wrapper.get('input[type="search"]').element as HTMLInputElement).value).toBe('specific')
    expect(wrapper.text()).toContain('Shared example')
    const patternCalls = vi.mocked(globalThis.fetch).mock.calls.filter(([url]) => String(url).includes('/operations/pattern.list/'))
    expect(patternCalls).toHaveLength(2)
    expect(JSON.parse(String(patternCalls[1][1]?.body)).arguments).toEqual({ response_mode: 'raw', query: 'specific', source: 'all', tags: [], limit: 25, cursor: null })
    wrapper.unmount()
  })

})

function projectFixture(id: number, name: string): Project {
  return {
    id,
    order_index: id,
    name,
    slug: name.toLowerCase(),
    domain: `${name.toLowerCase()}.test`,
    niche: 'platform',
    locale: 'en-US',
    is_active: true,
    schedule_json: null,
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
  }
}

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}
