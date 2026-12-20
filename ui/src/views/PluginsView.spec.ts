import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import PluginsView from './PluginsView.vue'

const ORIGINAL_FETCH = globalThis.fetch

async function chooseSort(wrapper: ReturnType<typeof mount>, label: string, name = 'Sort catalog') {
  const sort = wrapper.get(`button[aria-label="${name}"]`)
  await sort.trigger('click')
  const listbox = new DOMWrapper(document.body).get(`[role="listbox"][id="${sort.attributes('aria-controls')}"]`)
  const option = listbox.findAll('[role="option"]').find(option => option.text() === label)
  expect(option, `Sort option ${label}`).toBeDefined()
  await option!.trigger('click')
}

describe('PluginsView directory', () => {
  enableAutoUnmount(afterEach)
  beforeEach(() => setActivePinia(createPinia()))

  afterEach(() => {
    globalThis.fetch = ORIGINAL_FETCH
    vi.restoreAllMocks()
  })

  it('waits for initial plugin discovery before any related inventory, while warm refresh stays parallel', async () => {
    let resolve!: (response: Response) => void
    const calls: string[] = []
    globalThis.fetch = vi.fn(async input => {
      const url = String(input)
      if (url.includes('/plugins?')) return new Promise<Response>(yes => { resolve = yes })
      if (/providers\?|capabilities\?|\.list\/call/.test(url)) calls.push(url)
      if (url.endsWith('integration.list/call')) return json({ project_id: 1, items: [] })
      if (url.endsWith('action.list/call')) return json({ items: [], count: 0 })
      return json([])
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/plugins', component: PluginsView }] })
    await router.push('/projects/1/plugins')
    const wrapper = mount(PluginsView, { global: { plugins: [router, createPinia()] } })
    await flushPromises()
    expect(calls).toEqual([])
    expect(wrapper.get('[aria-label="Loading plugins"]').attributes('aria-busy')).toBe('true')
    resolve(json([]))
    await flushPromises()
    expect(calls).toHaveLength(4)
    await wrapper.get('button[aria-label="Refresh catalog"]').trigger('click')
    expect(calls).toHaveLength(8)
    resolve(json([]))
    await flushPromises()
    expect(wrapper.text()).toContain('No plugins installed')
    const refresh = wrapper.get('.ui-empty-state button')
    expect(refresh.text()).toBe('Refresh')
    await refresh.trigger('click')
    expect(calls).toHaveLength(12)
    resolve(json([]))
    await flushPromises()
  })

  it('brings provider marks, cross-catalog search, and provider browsing into the app', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/plugins?project_id=1&compact=true') {
        return json([
          {
            id: 1,
            slug: 'utils',
            name: 'Utilities',
            version: '1.0.0',
            description: 'Research and web extraction tools.',
            source: 'builtin',
            manifest_json: {},
            enabled_for_project: true,
            created_at: '2026-07-11T00:00:00Z',
            updated_at: '2026-07-11T00:00:00Z',
          },
          { id: 2, slug: 'seo', name: 'Other tools', description: 'Uses utils guides.', version: '1.0.0', source: 'builtin', enabled_for_project: true },
        ])
      }
      if (url === '/api/v1/providers?project_id=1') {
        return json([
          {
            id: 11,
            plugin_id: 1,
            plugin_slug: 'utils',
            key: 'firecrawl',
            name: 'Firecrawl',
            description: 'Crawl and extract websites.',
            auth_type: 'api-key',
            config_json: null,
          },
          { id: 12, plugin_id: 2, plugin_slug: 'seo', key: 'archive', name: 'Archive service', description: 'Uses utils guides.', auth_type: 'none' },
        ])
      }
      if (url === '/api/v1/capabilities?project_id=1') {
        return json([
          {
            id: 21,
            plugin_id: 1,
            plugin_slug: 'utils',
            key: 'crawl',
            name: 'Web crawling',
            description: '',
            kind: 'tool',
            config_json: null,
          },
        ])
      }
      if (url === '/api/v1/operations/action.list/call') {
        return json({ count: 1, items: [
          {
            id: 31,
            plugin_id: 1,
            plugin_slug: 'utils',
            provider_id: 11,
            provider_key: 'firecrawl',
            capability_key: 'crawl',
            key: 'crawl',
            name: 'Crawl website',
            description: 'Extract a website.',
            operation: 'read',
          },
        ] })
      }
      if (url === '/api/v1/resources?project_id=1') return json([])
      if (url === '/api/v1/operations/integration.list/call') return json({
        project_id: 1,
        items: [{
          plugin_slug: 'utils', provider_key: 'firecrawl', state: 'repair_required',
          total_action_count: 9, executable_action_count: 2, hidden_action_count: 4,
          next_action: { tool: 'auth.test', reason: 'Review the Account permissions.' },
        }],
      })
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/plugins', component: PluginsView }],
    })
    await router.push('/projects/1/plugins')
    await router.isReady()

    const wrapper = mount(
      { template: '<RouterView />' },
      { attachTo: document.body, global: { plugins: [router, createPinia()] } },
    )

    await vi.waitFor(() => expect(wrapper.text()).toContain('Utilities'))
    expect(wrapper.text()).toContain('1 service')
    expect(wrapper.get('img').attributes('src')).toBe('/images/integrations/firecrawl-icon.png')
    const panel = () => new DOMWrapper(document.body).get('[role="dialog"]')
    await wrapper.get('[aria-label="Details for Utilities"]').trigger('click')
    expect(panel().text()).toContain('Firecrawl')
    await panel().get('[data-service="firecrawl"]').trigger('click')
    expect(panel().text()).toContain('2 of 9 actions executable')
    await panel().findAll('button').find(button => button.text() === 'Back to Utilities')!.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(panel().get('[data-service="firecrawl"]').element)
    await panel().findAll('button').find(button => button.text() === 'Close')!.trigger('click')
    expect(wrapper.text()).not.toContain('Open Operations')
    expect(wrapper.find('a[href$="/operations"]').exists()).toBe(false)

    await wrapper.get('[data-trigger="services"][data-slug="utils"]').trigger('click')
    expect(wrapper.text()).toContain('Firecrawl')
    // A service whose description mentions the slug must not leak into this exact-plugin view.
    expect(wrapper.text()).not.toContain('Archive service')
    await wrapper.get('button[aria-label="Clear filters"]').trigger('click')
    expect(wrapper.text()).toContain('Archive service')

    const search = wrapper.get<HTMLInputElement>(
      'input[placeholder="Search plugins or services"]',
    )
    await search.setValue('crawl website')
    expect(wrapper.text()).toContain('Utilities')

    const providersTab = wrapper
      .findAll('button[role="tab"]')
      .find((button) => button.text().trim() === 'Services')
    expect(providersTab).toBeDefined()
    await providersTab?.trigger('click')
    await wrapper.get('[aria-label="Inspect Firecrawl"]').trigger('click')
    expect(panel().text()).toContain('Crawl and extract websites.')
    expect(wrapper.text()).toContain('Account repair required')
    expect(panel().text()).toContain('4 hidden from agent discovery')
    expect(panel().text()).toContain('Review the Account permissions.')
    expect(panel().findAll('a').find((link) => link.text() === 'Review connections')?.attributes('href'))
      .toBe('/projects/1/connections?section=services')

    await panel().findAll('button').find(button => button.text() === 'Close')!.trigger('click')
    await search.setValue('no matching tool')
    expect(wrapper.text()).toContain('No matching catalog items')
    expect(wrapper.get('.ui-empty-state button').text()).toBe('Clear filters')
    wrapper.get<HTMLButtonElement>('.ui-empty-state button').element.focus()
    await wrapper.get('.ui-empty-state button').trigger('click')
    expect(document.activeElement).toBe(search.element)
    expect(search.element.value).toBe('')
    expect(wrapper.text()).toContain('Archive service')
    await search.setValue('no matching tool')
    await wrapper.get('button[aria-label="Clear input"]').trigger('click')
    expect(wrapper.text()).toContain('Archive service')

    const pluginsTab = wrapper.findAll('button[role="tab"]').find((button) => button.text() === 'Plugins')
    await pluginsTab?.trigger('click')
    expect(wrapper.findAll('tbody strong').map((heading) => heading.text())).toEqual(['Other tools', 'Utilities'])
    await chooseSort(wrapper, 'Most actions')
    expect(wrapper.findAll('tbody strong').map((heading) => heading.text())).toEqual(['Utilities', 'Other tools'])
    await wrapper.get('button[aria-label="Refresh catalog"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.text()).toContain('Utilities'))
    expect(vi.mocked(fetch).mock.calls.filter(([input]) => String(input).endsWith('integration.list/call'))).toHaveLength(2)
    expect(vi.mocked(fetch).mock.calls.every(([input, init]) => !init?.method || init.method === 'GET'
      || ['integration.list/call', 'action.list/call'].some(path => String(input).endsWith(path)))).toBe(true)
    wrapper.unmount()
  })

  it('routes unconfigured Finance to its own setup without mutating plugin state', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/plugins?project_id=1&compact=true') {
        return json([{
          id: 1, slug: 'finance', name: 'Finance Operations', description: 'Finance tools',
          enabled_for_project: null, source: 'builtin', version: '1.0.0',
        }])
      }
      if (url === '/api/v1/operations/integration.list/call') return json({ project_id: 1, items: [] })
      if (url.endsWith('action.list/call')) return json({ items: [], count: 0 })
      return json([])
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/plugins', component: PluginsView }],
    })
    await router.push('/projects/1/plugins')
    await router.isReady()
    const pinia = createPinia()
    const wrapper = mount(PluginsView, { global: { plugins: [router, pinia] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('Finance Operations'))
    expect(wrapper.text()).toContain('Setup required')
    expect(wrapper.get('a[href="/projects/1/finance"]').text()).toBe('Open Finance')
    expect(wrapper.findAll('button').some(button => button.text().includes('Enable'))).toBe(false)
    expect(vi.mocked(fetch).mock.calls.every(([input, init]) => !init?.method || init.method === 'GET'
      || ['integration.list/call', 'action.list/call'].some(path => String(input).endsWith(path)))).toBe(true)
    wrapper.unmount()
  })

  it.each(['failed', 'empty'])('keeps catalog browsing usable when the inventory is %s', async (result) => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/operations/integration.list/call') {
        return result === 'failed' ? json({ detail: 'Unavailable' }, 503) : json({ project_id: 1, items: [] })
      }
      if (url.endsWith('action.list/call')) return json({ items: [], count: 0 })
      if (url === '/api/v1/plugins?project_id=1&compact=true') return json([{
        id: 1, slug: 'utils', name: 'Utilities', description: 'Tools',
        enabled_for_project: true, source: 'builtin', version: '1.0.0',
      }])
      if (url === '/api/v1/providers?project_id=1') return json([{
        id: 11, plugin_id: 1, plugin_slug: 'utils', key: 'firecrawl', name: 'Firecrawl',
        description: 'Crawl websites.', auth_type: 'api-key',
      }])
      return json([])
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/plugins', component: PluginsView }],
    })
    await router.push('/projects/1/plugins')
    await router.isReady()
    const wrapper = mount(PluginsView, { global: { plugins: [router, createPinia()] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('Utilities'))
    expect(wrapper.text().includes('Service availability could not be checked.')).toBe(result === 'failed')
    await wrapper.get('[data-trigger="services"]').trigger('click')
    await wrapper.get('button[aria-label="Inspect Firecrawl"]').trigger('click')
    const dialog = new DOMWrapper(document.body).get('[role="dialog"]')
    expect(dialog.text()).toContain('Crawl websites.')
    expect(dialog.text()).toContain('Availability unavailable')
    expect(wrapper.text()).toContain('Availability unavailable')
    expect(wrapper.text()).not.toContain('Account repair required')
    wrapper.unmount()
  })

  it('returns to the same plugin list, position and focus after clearing the service filter', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url.startsWith('/api/v1/plugins?')) return json([
        { id: 1, slug: 'utils', name: 'Utilities', enabled_for_project: true },
        { id: 2, slug: 'seo', name: 'SEO', enabled_for_project: true },
      ])
      if (url.startsWith('/api/v1/providers?')) return json([
        { id: 11, plugin_id: 1, plugin_slug: 'utils', key: 'crawl', name: 'Crawler', auth_type: 'none' },
        { id: 12, plugin_id: 2, plugin_slug: 'seo', key: 'audit', name: 'Auditor', auth_type: 'none' },
      ])
      if (url.endsWith('integration.list/call')) return json({ project_id: 1, items: [] })
      if (url.endsWith('action.list/call')) return json({ items: [], count: 0 })
      return json([])
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/plugins', component: PluginsView }] })
    await router.push('/projects/1/plugins')
    const wrapper = mount(PluginsView, { attachTo: document.body, global: { plugins: [router, createPinia()] } })
    await flushPromises()
    const search = wrapper.get<HTMLInputElement>('input[placeholder="Search plugins or services"]')
    await search.setValue('Utilities')
    await chooseSort(wrapper, 'Most actions')
    const catalog = wrapper.get<HTMLElement>('[aria-label="Plugin catalog"]').element
    catalog.scrollTop = 240
    await wrapper.get('[role="switch"]').trigger('click')
    await wrapper.get('[data-trigger="services"][data-slug="utils"]').trigger('click')
    expect(search.element.value).toBe('')
    expect(wrapper.text()).toContain('Crawler')
    expect(wrapper.text()).not.toContain('Auditor')
    const back = () => wrapper.findAll('button').find(button => button.text() === 'Back to plugins')!
    expect(back()).toBeDefined()
    await chooseSort(wrapper, 'All plugins', 'Filter by plugin')
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('Services')
    expect(wrapper.text()).toContain('Auditor')
    expect(back()).toBeDefined()
    await search.setValue('no service')
    await chooseSort(wrapper, 'Name')
    const calls = vi.mocked(fetch).mock.calls.length
    await back().trigger('click')
    expect(router.currentRoute.value.path).toBe('/projects/1/plugins')
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('Plugins')
    expect(search.element.value).toBe('Utilities')
    expect(wrapper.get('button[aria-label="Sort catalog"]').text()).toBe('Most actions')
    expect(wrapper.findAll('tbody strong').map(heading => heading.text())).toEqual(['Utilities'])
    await flushPromises()
    expect(wrapper.get('[role="switch"]').attributes('aria-checked')).toBe('true')
    expect(document.activeElement).toBe(wrapper.get('[data-trigger="services"][data-slug="utils"]').element)
    expect(wrapper.get<HTMLElement>('[aria-label="Plugin catalog"]').element.scrollTop).toBe(240)
    expect(vi.mocked(fetch).mock.calls).toHaveLength(calls)
    await wrapper.get('[data-trigger="services"][data-slug="utils"]').trigger('click')
    await router.push('/projects/2/plugins'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/2/plugins')
    expect(wrapper.text()).not.toContain('Utilities')
    expect(wrapper.text()).not.toContain('Crawler')
    expect(wrapper.find('[aria-label="Service catalog"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['empty', 'failed', 'no-services'])('supports the %s catalog read state and refresh', async (state) => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/plugins?project_id=1&compact=true') {
        if (state === 'failed') return json({ detail: 'Catalog read failed' }, 503)
        return json(state === 'empty' ? [] : [{ id: 1, slug: 'agency', name: 'Agency', enabled_for_project: true }])
      }
      if (url.endsWith('integration.list/call')) return json({ project_id: 1, items: [] })
      if (url.endsWith('action.list/call')) return json({ items: [], count: 0 })
      return json([])
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/plugins', component: PluginsView }] })
    await router.push('/projects/1/plugins')
    const wrapper = mount(PluginsView, { global: { plugins: [router, createPinia()] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain(state === 'failed' ? 'Catalog read failed' : state === 'empty' ? 'No plugins installed' : 'Agency'))
    if (state === 'no-services') {
      await wrapper.findAll('button[role="tab"]').find((button) => button.text() === 'Services')?.trigger('click')
      expect(wrapper.text()).toContain('No services available')
      expect(wrapper.text()).not.toContain('No plugins installed')
    }
    expect(wrapper.find('button[aria-label="Refresh catalog"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('searches past 25 actions and keeps filters, focus and rows mounted during a failed refresh', async () => {
    let release!: (response: Response) => void
    let pending = false
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url.includes('/plugins?')) return json([{ id: 1, slug: 'utils', name: 'Utilities', enabled_for_project: true }])
      if (url.includes('/providers?')) return json([{ id: 1, plugin_slug: 'utils', key: 'mock', name: 'Mock', auth_type: 'none' }])
      if (url.endsWith('integration.list/call')) return json({ project_id: 1, items: [] })
      if (url.endsWith('action.list/call')) {
        if (pending) return new Promise<Response>(resolve => { release = resolve })
        return json({ count: 31, items: Array.from({ length: 31 }, (_, i) => ({
          plugin_slug: 'utils', provider_key: 'mock', name: `Action ${i}`, description: `Description ${i}`,
          key: `action.${i}`, operation: `operation.${i}`,
        })) })
      }
      return json([])
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id/plugins', component: PluginsView }] })
    await router.push('/projects/1/plugins')
    const wrapper = mount(PluginsView, { attachTo: document.body, global: { plugins: [router, createPinia()] } })
    await flushPromises()
    const search = wrapper.get<HTMLInputElement>('input[placeholder="Search plugins or services"]')
    await search.setValue('operation.30')
    expect(wrapper.text()).toContain('Utilities')
    const row = wrapper.get('[data-trigger="identity"][data-slug="utils"]').element
    search.element.focus()
    pending = true
    await wrapper.get('button[aria-label="Refresh catalog"]').trigger('click')
    expect(wrapper.get('[data-trigger="identity"][data-slug="utils"]').element).toBe(row)
    expect(wrapper.get('input').element).toBe(search.element)
    expect(document.activeElement).toBe(search.element)
    release(json({ detail: 'Catalog retry failed' }, 503))
    await flushPromises()
    expect(wrapper.text()).toContain('Catalog retry failed')
    expect(wrapper.get('[data-trigger="identity"][data-slug="utils"]').element).toBe(row)
    expect(search.element.value).toBe('operation.30')
    expect(document.activeElement).toBe(search.element)
    wrapper.unmount()
  })
})

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}
