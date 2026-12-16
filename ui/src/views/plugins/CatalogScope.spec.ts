import { afterEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, createWebHistory } from 'vue-router'
import App from '@/App.vue'
import { withDialogHistory } from '@/lib/dialogHistory'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { useProjectsStore } from '@/stores/projects'
import PluginsView from '../PluginsView.vue'
import PluginDomainView from '../PluginDomainView.vue'
import WorkflowDetailView from '../WorkflowDetailView.vue'
import { page, plugin, workflow } from '../plugin-domain/testSupport'

const directory = '/projects/1/plugins'
const domain = directory + '/engineering'
const detail = domain + '/workflows/engineering.tracked-delivery'
function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}
async function open(path = directory, { web = false, shell = false } = {}) {
  const data = { change: '', failServices: false, failStatus: false, hold: '' }
  let finish!: () => void
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo) => {
    const url = String(input)
    const plugins = [
      { ...plugin('engineering', ['workflows', 'saved']), id: data.change === 'replace' ? 7 : 1, enabled_for_project: data.change !== 'disable' },
      { ...plugin('branding', ['saved'], data.change !== 'other'), id: 2 },
    ].filter(item => data.change !== 'missing' || item.slug !== 'engineering')
    const rows = plugins.filter(item => item.enabled_for_project).map(item => ({
      id: item.id + 30, plugin_id: item.id, plugin_slug: item.slug, key: 'metrics',
      name: item.id === 1 ? 'Original service' : item.id === 7 ? 'Replacement service' : 'Other service',
      auth_type: 'none',
    }))
    let result: Response
    if (url.includes('/plugins?')) result = data.change === 'deny' ? json({ detail: 'Access denied' }, 403) : json(plugins)
    else if (url.includes('/workflow-templates?')) result = json({ templates: [
      workflow().summary, { ...workflow('engineering.other').summary, name: 'Another' },
    ] })
    else if (url.includes('/workflow-templates/')) result = json(workflow())
    else if (url.includes('/providers?')) result = data.failServices ? json({ detail: 'Services unavailable' }, 503) : json(rows)
    else if (url.includes('/capabilities?')) result = json(rows.map(row => ({ ...row, name: row.name + ' capability' })))
    else if (url.endsWith('action.list/call')) result = json({ count: rows.length, items: rows.map(row =>
      ({ ...row, provider_key: row.key, provider_id: row.id, name: row.name + ' action' })) })
    else if (url.endsWith('integration.list/call')) {
      result = data.failStatus ? json({ detail: 'Status unavailable' }, 503) : json({ project_id: 1, items: rows.map(row => ({
        plugin_slug: row.plugin_slug, provider_key: row.key, state: 'connected', total_action_count: 1,
        executable_action_count: 1, hidden_action_count: 0,
      })) })
    } else return url.includes('/resources?') ? json([]) : json(page([]))
    if (data.hold && url.includes(data.hold)) await new Promise<void>(resolve => { finish = resolve })
    return result
  }))
  if (web) window.history.replaceState(null, '', path)
  const router = createRouter({ history: withDialogHistory(web ? createWebHistory() : createMemoryHistory()), routes: [
    { path: '/projects/:id/plugins', component: PluginsView },
    { path: '/projects/:id/plugins/:pluginSlug', component: PluginDomainView },
    { path: '/projects/:id/plugins/:pluginSlug/workflows/:templateKey', component: WorkflowDetailView },
    { path: '/projects/:id/setup', component: { template: '<div />' } },
    { path: '/projects/:id/library', component: { template: '<div />' } },
  ] })
  await router.push(path)
  const pinia = createPinia()
  if (shell) {
    const projects = useProjectsStore(pinia)
    projects.items = [{
      id: 1, order_index: 1, name: 'Primary', slug: 'primary', domain: 'primary.test',
      niche: 'platform', locale: 'en-US', is_active: true, schedule_json: null,
      created_at: '2026-06-01T00:00:00Z', updated_at: '2026-06-01T00:00:00Z',
    }]
    projects.catalogComplete = true
  }
  const wrapper = mount(shell ? App : { template: '<RouterView />' }, {
    attachTo: document.body, global: { plugins: [router, pinia], stubs: { DesktopUpdatePrompt: true } },
  })
  await flushPromises()
  const catalog = useStackOsCatalogStore(pinia)
  async function refresh() {
    await wrapper.get('[aria-label="Refresh catalog"]').trigger('click')
    await flushPromises()
  }
  async function resume() {
    data.hold = ''
    finish()
    await flushPromises()
  }
  async function services() {
    await wrapper.findAll('[role="tab"]').find(row => row.text() === 'Services')!.trigger('click')
  }
  async function fromDetails() {
    await wrapper.get('input[type="search"]').setValue('Engineering')
    await wrapper.get('[aria-label="Details for Engineering"]').trigger('click')
    await flushPromises()
    await new DOMWrapper(document.body).get(`[role="dialog"] a[href="${domain}"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(domain)
  }
  return { router, wrapper, catalog, data, refresh, resume, services, fromDetails }
}

describe('Catalog scope and domain navigation', () => {
  enableAutoUnmount(afterEach)
  afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

  it('returns a direct domain link to its project without inventing a directory origin', async () => {
    const { wrapper, router } = await open(domain)
    await wrapper.get(`a[href="${directory}"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe(directory)
    expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe('')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it.each(['disable', 'replace'])('does not restore the old inspection after %s while visiting the domain', async change => {
    const { router, wrapper, catalog, data, fromDetails } = await open()
    await fromDetails()
    data.change = change
    await catalog.refreshPlugins(1)
    await flushPromises()
    if (change === 'disable') data.change = ''
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe(directory)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe('')
  })

  it.each(['Services', 'clear search', 'reset switch', 'focus'])('preserves a newer %s choice while the directory is returning', async choice => {
    const { router, wrapper, data, fromDetails, services, resume } = await open()
    await fromDetails()
    data.hold = '/providers?'
    router.back()
    await flushPromises()
    const input = wrapper.get<HTMLInputElement>('input[type="search"]')
    if (choice === 'Services') await services()
    else if (choice === 'focus') input.element.focus()
    else if (choice === 'clear search') {
      await input.setValue('branding')
      await input.setValue('')
    } else {
      await wrapper.get('[role="switch"]').trigger('click')
      await wrapper.get('[role="switch"]').trigger('click')
    }
    const focused = document.activeElement
    await resume()
    expect(wrapper.find('[aria-label="Service catalog"]').exists()).toBe(choice === 'Services')
    expect(input.element.value).toBe('')
    expect(document.activeElement).toBe(focused)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it.each(['untouched', 'Help', 'Help closed', 'shortcut', 'rail', 'touchmove', 'pointerdown'])(
    'respects %s in the app while returning from a plugin drawer', async choice => {
      const { router, wrapper, data, fromDetails, resume } = await open(directory, { shell: true })
      await fromDetails()
      data.hold = '/providers?'
      router.back()
      await flushPromises()
      expect(router.currentRoute.value.path).toBe(directory)
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      const rail = wrapper.get<HTMLButtonElement>('button[aria-controls="enabled-plugins"]')
      if (choice === 'rail') rail.element.focus()
      if (choice === 'touchmove' || choice === 'pointerdown') await rail.trigger(choice)
      if (choice === 'shortcut') window.dispatchEvent(new KeyboardEvent('keydown', { key: '?' }))
      if (choice.startsWith('Help')) await wrapper.get('[aria-label="Help"]').trigger('click')
      await flushPromises()
      if (choice.startsWith('Help') || choice === 'shortcut') {
        expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Help and shortcuts')
      }
      if (choice === 'Help closed') {
        router.back()
        await flushPromises()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
      }
      const focused = document.activeElement
      const dialogs = [...document.querySelectorAll('[role="dialog"]')]
      await resume()
      const untouched = choice === 'untouched'
      expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe(untouched ? 'Engineering' : '')
      if (untouched) expect(document.activeElement?.getAttribute('href')).toBe(domain)
      else {
        expect([...document.querySelectorAll('[role="dialog"]')]).toEqual(dialogs)
        expect(document.activeElement).toBe(focused)
      }
    },
  )

  it.each(['untouched', 'local', 'shell', 'late list'])('respects %s focus through domain discovery and workflow reads', async choice => {
    const { router, wrapper, data, resume } = await open(domain, { shell: true })
    await wrapper.get('[aria-label="Search workflows"]').setValue('Tracked')
    await wrapper.get(`a[href="${detail}"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(detail)
    data.hold = choice === 'late list' ? '/workflow-templates?' : '/plugins?'
    router.back()
    await flushPromises()
    expect(wrapper.find('[aria-label="Loading domain"]').exists()).toBe(choice !== 'late list')
    const target = wrapper.get<HTMLElement>(choice === 'local' ? `main a[href="${directory}"]` : 'button[aria-label="Help"]')
    if (choice !== 'untouched') target.element.focus()
    await resume()
    const untouched = choice === 'untouched'
    expect(wrapper.get<HTMLInputElement>('[aria-label="Search workflows"]').element.value).toBe(untouched ? 'Tracked' : '')
    expect(document.activeElement).toBe(untouched ? wrapper.get(`a[href="${detail}"]`).element : target.element)
  })

  it.each(['settles', 'is canceled', 'leaves the route'])('detaches temporary input listeners when a return %s', async action => {
    const { router, data, fromDetails, resume } = await open()
    await fromDetails()
    data.hold = '/providers?'
    const listeners = vi.spyOn(window, 'addEventListener')
    router.back()
    await flushPromises()
    const options = listeners.mock.calls.find(([name]) => name === 'touchmove')?.[2]
    const signal = typeof options === 'object' ? options.signal : undefined
    expect(signal?.aborted).toBe(false)
    if (action === 'settles') await resume()
    else {
      if (action === 'is canceled') window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' }))
      else await router.push('/projects/1/library')
      expect(signal?.aborted).toBe(true)
      await resume()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
    }
    expect(signal?.aborted).toBe(true)
  })

  it.each(['unchanged', 'other', 'disable', 'deny'])('validates the original domain and directory visits after %s in workflow', async change => {
    const { router, wrapper, catalog, data, fromDetails } = await open(directory, { web: true })
    async function back(path: string) {
      router.back()
      await vi.waitFor(() => expect(router.currentRoute.value.path).toBe(path))
      await flushPromises()
    }
    try {
      await fromDetails()
      await wrapper.get('input[type="search"]').setValue('Tracked')
      const link = `a[href="${detail}"]`
      await wrapper.get(link).trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe(detail)
      const valid = change === 'unchanged' || change === 'other'
      const original = catalog.capturePluginScope(1, 'engineering')
      if (change !== 'unchanged') {
        for (const state of [change, '']) {
          data.change = state
          await wrapper.get('[aria-label="Refresh workflow"]').trigger('click')
          await flushPromises()
          expect(original()).toBe(valid)
        }
      }
      expect(catalog.enabledPlugins.some(item => item.slug === 'engineering')).toBe(true)
      await back(domain)
      expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe(valid ? 'Tracked' : '')
      expect(document.activeElement === wrapper.get(link).element).toBe(valid)
      await back(directory)
      expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe(valid ? 'Engineering' : '')
      expect(!!document.querySelector('[role="dialog"]')).toBe(valid)
    } finally {
      router.options.history.destroy()
    }
  })

  it('keeps the newer domain section and its focus when workflows arrive late', async () => {
    const { router, wrapper, data, fromDetails, resume } = await open(directory, { web: true })
    try {
      await fromDetails()
      await wrapper.get('input[type="search"]').setValue('Tracked')
      await wrapper.get(`a[href="${detail}"]`).trigger('click')
      await flushPromises()
      data.hold = '/workflow-templates?'
      router.back()
      await vi.waitFor(() => expect(router.currentRoute.value.path).toBe(domain))
      await flushPromises()
      const saved = wrapper.findAll('[role="tab"]').find(tab => tab.text() === 'Saved information')!
      await saved.trigger('click')
      await resume()
      expect(saved.attributes('aria-selected')).toBe('true')
      expect(wrapper.get<HTMLInputElement>('[aria-label="Search workflows"]').element.value).toBe('')
      expect(document.activeElement?.getAttribute('href')).not.toBe(detail)
    } finally {
      router.options.history.destroy()
    }
  })

  it.each(['unchanged', 'disable', 'deny', 'replace'])('checks the originating plugin after %s during service browsing', async change => {
    const { wrapper, data, refresh } = await open()
    await wrapper.get('input[type="search"]').setValue('Engineering')
    await wrapper.get('[aria-label="Sort catalog"]').trigger('click')
    await new DOMWrapper(document.body).findAll('[role="option"]').find(row => row.text() === 'Most actions')!.trigger('click')
    await wrapper.get('[data-trigger="services"]').trigger('click')
    expect(wrapper.get('[aria-label="Service catalog"]').text()).toContain('Original service')
    data.change = change
    await refresh()
    if (change === 'disable' || change === 'deny') {
      data.change = ''
      await refresh()
    }
    await wrapper.findAll('[role="tab"]').find(tab => tab.text() === 'Plugins')!.trigger('click')
    await flushPromises()
    const valid = change === 'unchanged'
    expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe(valid ? 'Engineering' : '')
    expect(wrapper.get('[aria-label="Sort catalog"]').text()).toBe(valid ? 'Most actions' : 'Name')
    expect(document.activeElement?.getAttribute('data-trigger') === 'services').toBe(valid)
  })

  it('does not reopen a nested service after a plugin disable and reauthorization', async () => {
    const { wrapper, data, refresh } = await open()
    await wrapper.get('[aria-label="Details for Engineering"]').trigger('click')
    await flushPromises()
    const body = new DOMWrapper(document.body)
    await body.get('[role="dialog"] [data-service]').trigger('click')
    expect(body.get('[role="dialog"]').text()).toContain('Original service')
    data.change = 'disable'
    await refresh()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    data.change = ''
    await refresh()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it.each(['disable', 'missing', 'replace'])('retires only the changed plugin on %s through failed reads and recovery', async change => {
    const { wrapper, data, catalog, refresh, services } = await open()
    await services()
    await wrapper.get('[aria-label="Inspect Original service"]').trigger('click')
    data.failServices = data.failStatus = true
    await refresh()
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Original service')
    data.change = change
    await refresh()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.text()).not.toContain('Original service')
    expect(wrapper.text()).toContain('Other service')
    for (const rows of [catalog.providers, catalog.capabilities, catalog.actions]) {
      expect(rows.map(row => row.plugin_slug)).toEqual(['branding'])
    }
    if (change !== 'replace') data.change = ''
    await refresh()
    expect(wrapper.text()).not.toContain('Original service')
    data.failServices = false
    await refresh()
    const table = wrapper.get('tbody')
    expect(table.text()).toContain(change === 'replace' ? 'Replacement service' : 'Original service')
    expect(table.findAll('tr').filter(row => row.text().includes('Connected'))).toHaveLength(1)
    await wrapper.get('[role="switch"]').trigger('click')
    expect(table.findAll('tr')).toHaveLength(1)
    expect(table.text()).toContain('Other service')
    data.failStatus = false
    await refresh()
    expect(table.findAll('tr')).toHaveLength(2)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it.each(['integration.list/call', '/providers?'])('refuses late %s after a compact plugin disable and re-enable', async hold => {
    const { wrapper, data, catalog, refresh, resume, services } = await open()
    await services()
    data.hold = hold
    await refresh()
    data.change = 'disable'
    await catalog.refreshPlugins(1)
    expect(wrapper.text()).not.toContain('Original service')
    data.change = ''
    await catalog.refreshPlugins(1)
    await resume()
    expect(wrapper.text()).not.toContain('Original service')
    expect(wrapper.text()).toContain('Other service')
    data.failStatus = true
    await refresh()
    expect(wrapper.get('tbody').findAll('tr').filter(row => row.text().includes('Connected'))).toHaveLength(1)
  })

  it.each([['open', 'browser'], ['open', 'control'], ['details', 'browser'], ['details', 'control']])(
    'returns from %s by %s after the directory read, preserving the correct disclosure and opener',
    async (trigger, back) => {
      const { wrapper, router, data, resume } = await open()
      await wrapper.get('input[type="search"]').setValue('Engineering')
      await wrapper.get('[role="switch"]').trigger('click')
      await wrapper.get('[aria-label="Sort catalog"]').trigger('click')
      const body = new DOMWrapper(document.body)
      await body.findAll('[role="option"]').find(row => row.text() === 'Most actions')!.trigger('click')
      const selector = trigger === 'open' ? `a[href="${domain}"]` : '[aria-label="Details for Engineering"]'
      const list = () => wrapper.get<HTMLElement>('[aria-label="Plugin catalog"]').element
      list().scrollTop = 210
      const opener = wrapper.get<HTMLElement>(selector)
      opener.element.focus()
      if (trigger === 'details') {
        await opener.trigger('click')
        await flushPromises()
      }
      await body.get(`${trigger === 'details' ? '[role="dialog"] ' : ''}a[href="${domain}"]`).trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe(domain)
      data.hold = '/providers?'
      if (back === 'browser') router.back()
      else await wrapper.get(`a[href="${directory}"]`).trigger('click')
      await flushPromises()
      await resume()
      expect(router.currentRoute.value.path).toBe(directory)
      expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe('Engineering')
      expect(wrapper.get('[aria-label="Sort catalog"]').text()).toBe('Most actions')
      expect(wrapper.get('[role="switch"]').attributes('aria-checked')).toBe('true')
      expect(list().scrollTop).toBe(210)
      if (trigger === 'details') {
        const panel = body.get('[role="dialog"]')
        expect(document.activeElement).toBe(panel.get(`a[href="${domain}"]`).element)
        await panel.trigger('keydown', { key: 'Escape' })
        await flushPromises()
      }
      expect(document.activeElement).toBe(wrapper.get(selector).element)
    },
  )
})
