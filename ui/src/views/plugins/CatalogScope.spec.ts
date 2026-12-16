import { afterEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { withDialogHistory } from '@/lib/dialogHistory'
import { useStackOsCatalogStore } from '@/stores/plugins'
import PluginsView from '../PluginsView.vue'
import PluginDomainView from '../PluginDomainView.vue'
import { page, plugin } from '../plugin-domain/testSupport'

const directory = '/projects/1/plugins'
const domain = directory + '/engineering'
function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}
async function open(path = directory) {
  const data = { change: '', failServices: false, failStatus: false, hold: '' }
  let finish!: () => void
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo) => {
    const url = String(input)
    const plugins = [
      { ...plugin('engineering', ['saved']), id: data.change === 'replace' ? 7 : 1, enabled_for_project: data.change !== 'disable' },
      { ...plugin('branding', ['saved']), id: 2 },
    ].filter(item => data.change !== 'missing' || item.slug !== 'engineering')
    const rows = plugins.filter(item => item.enabled_for_project).map(item => ({
      id: item.id + 30, plugin_id: item.id, plugin_slug: item.slug, key: 'metrics',
      name: item.id === 1 ? 'Original service' : item.id === 7 ? 'Replacement service' : 'Other service',
      auth_type: 'none',
    }))
    let result: Response
    if (url.includes('/plugins?')) result = json(plugins)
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
  const router = createRouter({ history: withDialogHistory(createMemoryHistory()), routes: [
    { path: '/projects/:id/plugins', component: PluginsView },
    { path: '/projects/:id/plugins/:pluginSlug', component: PluginDomainView },
    { path: '/projects/:id/library', component: { template: '<div />' } },
  ] })
  await router.push(path)
  const pinia = createPinia()
  const wrapper = mount({ template: '<RouterView />' }, { attachTo: document.body, global: { plugins: [router, pinia] } })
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
  return { router, wrapper, catalog, data, refresh, resume, services }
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
    const { router, wrapper, catalog, data } = await open()
    await wrapper.get('input[type="search"]').setValue('Engineering')
    await wrapper.get('[aria-label="Details for Engineering"]').trigger('click')
    await flushPromises()
    await new DOMWrapper(document.body).get(`[role="dialog"] a[href="${domain}"]`).trigger('click')
    await flushPromises()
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
