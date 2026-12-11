import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, onBeforeUnmount, onMounted } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import CatalogueRoot from '@/CatalogueRoot.vue'
import { clearAuthStore } from '@/lib/client'
import { openTrackerStatusStream } from '@/lib/task-tracker/liveEvents'
import { registerAuthStoreWithClient, useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import { useStackOsCatalogStore } from '@/stores/plugins'
import ConnectionsView from '@/views/ConnectionsView.vue'
import HomeView from '@/views/HomeView.vue'
import SchedulesTab from '@/views/project-detail/SchedulesTab.vue'

vi.mock('@/lib/task-tracker/liveEvents', () => ({
  openTrackerStatusStream: vi.fn(() => ({ close: vi.fn() })),
}))

const ORIG_FETCH = globalThis.fetch

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

describe('Phase F4 UI continuity, skeleton, and project-switch scope fixes', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.mocked(openTrackerStatusStream).mockClear()
  })

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    clearAuthStore()
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('CatalogueRoot retains active RouterView with a retry banner on transient 503 and unmounts on 403', async () => {
    let projectsStatus = 200
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input)
      if (path.endsWith('ui-token')) {
        return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
      }
      if (path.endsWith('session')) {
        return json({ status: 'authenticated', user_id: 'u1', environment_id: 'e1', csrf_token: 'csrf-1' })
      }
      if (path.startsWith('/api/v1/projects?')) {
        if (projectsStatus !== 200) return json({ detail: `err-${projectsStatus}` }, projectsStatus)
        return json({ items: [{ id: 1, name: 'Alpha', is_active: true, order_index: 1 }], next_cursor: null, total_estimate: 1 })
      }
      return json({ items: [], next_cursor: null })
    }) as typeof fetch

    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    registerAuthStoreWithClient(auth)
    await auth.bootstrap()

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/projects/:id/tasks', component: { template: '<div data-active-view>Mounted task route</div>' } },
        { path: '/projects/:id/schedules', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(CatalogueRoot, {
      attachTo: document.body,
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === 'Alpha')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)

    // Transient 503 background refresh keeps <RouterView> mounted and surfaces a non-destructive retry banner
    const projects = useProjectsStore(pinia)
    projectsStatus = 503
    await projects.readCataloguePage()
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('Could not refresh projects')
    expect(wrapper.findAll('button').some((b) => b.text() === 'Retry')).toBe(true)

    // 403 authority loss unmounts the active view immediately
    projectsStatus = 403
    await projects.readCataloguePage()
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(false)
    expect(projects.items).toEqual([])
    wrapper.unmount()
  })

  it('CatalogueRoot preserves mounted active view across same-user ready -> renewing -> ready, and resets on sign-out or user switch', async () => {
    let mounts = 0
    let unmounts = 0
    const ActiveChild = defineComponent({
      setup() {
        onMounted(() => { mounts += 1 })
        onBeforeUnmount(() => { unmounts += 1 })
        return {}
      },
      template: '<div data-active-view>Mounted task route</div>',
    })

    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input)
      if (path.endsWith('ui-token')) {
        return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
      }
      if (path.endsWith('session')) {
        return json({ status: 'authenticated', user_id: 'user-a', environment_id: 'e1', csrf_token: 'csrf-a' })
      }
      if (path.startsWith('/api/v1/projects?')) {
        return json({ items: [{ id: 1, name: 'Alpha', is_active: true, order_index: 1 }], next_cursor: null, total_estimate: 1 })
      }
      return json({ items: [], next_cursor: null })
    }) as typeof fetch

    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    registerAuthStoreWithClient(auth)
    await auth.bootstrap()

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/projects/:id/tasks', component: ActiveChild },
        { path: '/projects/:id/schedules', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(CatalogueRoot, {
      attachTo: document.body,
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === 'Alpha')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)
    expect(mounts).toBe(1)
    expect(unmounts).toBe(0)

    const projects = useProjectsStore(pinia)

    // Silent token renewal: ready -> renewing -> ready must keep view mounted and avoid sign-in flash
    auth.state = { kind: 'renewing' }
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(projects.items).toHaveLength(1)
    expect(unmounts).toBe(0)

    auth.state = { kind: 'ready' }
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)
    expect(mounts).toBe(1)
    expect(unmounts).toBe(0)

    // User switch (user-a -> user-b) must immediately clear catalogue and unmount the active view
    auth.userId = 'user-b'
    auth.csrfToken = 'csrf-b'
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(false)
    expect(projects.items).toEqual([])
    expect(unmounts).toBe(1)

    // Re-load as user-b, re-enter project view, then sign out -> must clear & show sign-in immediately
    await projects.readCataloguePage()
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text() === 'Alpha')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-active-view]').exists()).toBe(true)
    expect(mounts).toBe(2)

    auth.expire()
    await flushPromises()
    expect(auth.state.kind).toBe('signed_out')
    expect(wrapper.find('[data-active-view]').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(projects.items).toEqual([])
    expect(unmounts).toBe(2)
    wrapper.unmount()
  })

  it('HomeView renders UiSkeleton cards during initial server-mode project loading', async () => {
    globalThis.fetch = vi.fn(async () => json({ accounts: [], providers: [], summary_only: true })) as typeof fetch
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.state = { kind: 'ready' }
    const projects = useProjectsStore(pinia)
    projects.loading = true
    projects.items = []
    projects.error = null

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: HomeView }],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(RouterView, {
      global: { plugins: [pinia, router], stubs: { teleport: true } },
    })
    await flushPromises()

    expect(wrapper.find('[aria-label="Loading projects"]').exists()).toBe(true)
    expect(wrapper.findAll('.ui-skeleton').length).toBeGreaterThan(0)
    expect(wrapper.text()).not.toContain('No projects yet')
    wrapper.unmount()
  })

  it('SchedulesTab re-subscribes SSE and scopes refreshing per projectId across route updates', async () => {
    const closeFirst = vi.fn()
    const closeSecond = vi.fn()
    vi.mocked(openTrackerStatusStream)
      .mockReturnValueOnce({ close: closeFirst } as never)
      .mockReturnValueOnce({ close: closeSecond } as never)

    const p1Pending = deferred<Response>()
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const args = init?.body ? JSON.parse(String(init.body)).arguments : {}
      if (url.includes('schedule.list') && args.project_id === 1) return p1Pending.promise
      return json({ items: [], next_cursor: null })
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/schedules', component: SchedulesTab }],
    })
    await router.push('/projects/1/schedules')
    await router.isReady()

    const wrapper = mount(RouterView, {
      global: { plugins: [router], stubs: { teleport: true } },
    })
    await flushPromises()
    expect(openTrackerStatusStream).toHaveBeenCalledTimes(1)
    expect(vi.mocked(openTrackerStatusStream).mock.calls[0]?.[0]).toMatchObject({ projectId: 1 })

    // Switch project in place while project 1 refresh is still pending
    await router.push('/projects/2/schedules')
    await flushPromises()

    expect(closeFirst).toHaveBeenCalledOnce()
    expect(openTrackerStatusStream).toHaveBeenCalledTimes(2)
    expect(vi.mocked(openTrackerStatusStream).mock.calls[1]?.[0]).toMatchObject({ projectId: 2 })
    const p2ListCalled = vi.mocked(fetch).mock.calls.some(([url, init]) =>
      String(url).includes('schedule.list') && String(init?.body ?? '').includes('"project_id":2'),
    )
    expect(p2ListCalled).toBe(true)

    p1Pending.resolve(json({ items: [] }))
    await flushPromises()
    wrapper.unmount()
    expect(closeSecond).toHaveBeenCalledOnce()
  })

  it('ConnectionsView shows Checking… while topology/ingress reads are in flight and releases credentials on project switch', async () => {
    const topologyPending = deferred<Response>()
    const ingressPending = deferred<Response>()
    const p2AuthPending = deferred<Response>()

    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts') {
        return json({ project_id: null, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/projects/2/connections/accounts') {
        return p2AuthPending.promise
      }
      if (url.includes('communicationProfile.list') || url.includes('communicationSurface.list')) {
        return topologyPending.promise
      }
      if (url.includes('ingressEndpoint.status')) {
        return ingressPending.promise
      }
      return json({ items: [], next_cursor: null, total_estimate: 0 })
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()

    const wrapper = mount(RouterView, {
      global: { plugins: [router], stubs: { teleport: true } },
    })
    await flushPromises()

    // Initial load completes once topology & ingress resolve
    topologyPending.resolve(json({ items: [], next_cursor: null, total_estimate: 0 }))
    ingressPending.resolve(json({ configured: true, ready: true, routes: [] }))
    await flushPromises()
    expect(wrapper.text()).toContain('Reachable')

    // On a subsequent partial refresh where topology/ingress fail or reset and are re-fetched,
    // in-flight topology/ingress reads render 'Checking…' instead of premature 'Unavailable'.
    const inflightProfiles = deferred<Response>()
    const inflightSurfaces = deferred<Response>()
    const inflightIngress = deferred<Response>()
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts') {
        return json({ project_id: null, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/projects/2/connections/accounts') {
        return p2AuthPending.promise
      }
      if (url.includes('communicationProfile.list')) return inflightProfiles.promise
      if (url.includes('communicationSurface.list')) return inflightSurfaces.promise
      if (url.includes('ingressEndpoint.status')) return inflightIngress.promise
      return json({ items: [], next_cursor: null, total_estimate: 0 })
    }) as typeof fetch

    const catalog = useStackOsCatalogStore()
    const releaseSpy = vi.spyOn(catalog, 'releaseAuth')
    await router.push('/projects/2/connections')
    await flushPromises()

    expect(releaseSpy).toHaveBeenCalledWith(1)
    expect(wrapper.find('[aria-label="Loading connection state"]').exists()).toBe(true)

    p2AuthPending.resolve(json({ project_id: 2, provider_key: null, providers: [], accounts: [] }))
    await flushPromises()
    // Simulate authStatus loaded while topology/ingress are still in flight (e.g. after Refresh)
    inflightProfiles.resolve(json({ detail: 'Temporary error' }, 503))
    inflightSurfaces.resolve(json({ detail: 'Temporary error' }, 503))
    inflightIngress.resolve(json({ detail: 'Temporary error' }, 503))
    await flushPromises()
    expect(wrapper.text()).toContain('Unavailable')

    const retryProfiles = deferred<Response>()
    const retrySurfaces = deferred<Response>()
    const retryIngress = deferred<Response>()
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts') {
        return json({ project_id: null, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/projects/2/connections/accounts') {
        return json({ project_id: 2, provider_key: null, providers: [], accounts: [] })
      }
      if (url.includes('communicationProfile.list')) return retryProfiles.promise
      if (url.includes('communicationSurface.list')) return retrySurfaces.promise
      if (url.includes('ingressEndpoint.status')) return retryIngress.promise
      return json({ items: [], next_cursor: null, total_estimate: 0 })
    }) as typeof fetch

    await wrapper.findAll('button').find((b) => b.text().trim() === 'Refresh')!.trigger('click')
    await flushPromises()
    const summarySection = wrapper.get('[aria-labelledby="connection-state-title"]')
    expect(summarySection.text()).toContain('Checking…')
    expect(summarySection.text()).not.toContain('Unavailable')

    retryProfiles.resolve(json({ items: [], next_cursor: null, total_estimate: 0 }))
    retrySurfaces.resolve(json({ items: [], next_cursor: null, total_estimate: 0 }))
    retryIngress.resolve(json({ configured: true, ready: true, routes: [] }))
    await flushPromises()
    expect(summarySection.text()).toContain('Reachable')
    wrapper.unmount()
  })
})
