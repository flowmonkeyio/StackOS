import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import PluginDomainView from './PluginDomainView.vue'
import { openView, page, plugin, workflow } from './plugin-domain/testSupport'
import { ApiError } from '@/lib/client'
import { useStackOsCatalogStore } from '@/stores/plugins'

const client = vi.hoisted(() => ({ apiFetch: vi.fn() }))
vi.mock('@/lib/client', async importOriginal => ({ ...await importOriginal<typeof import('@/lib/client')>(), apiFetch: client.apiFetch, formatApiError: (e: unknown) => String(e) }))
const record = (id: number, key = 'engineering-decision', project_id = 1, plugin_slug = 'engineering') => ({ id, project_id, plugin_slug, resource_id: key === 'engineering-decision' ? 1 : 2, resource_key: key, title: `Same title ${id}`, data_json: { decision: `Exact saved decision ${id}` }, created_at: '2026-11-09' })
const wrappers: Awaited<ReturnType<typeof openView>>['wrapper'][] = []
async function open(path = '/projects/1/plugins/engineering') {
  const result = await openView(PluginDomainView, path)
  wrappers.push(result.wrapper)
  await flushPromises()
  return result
}
function button(wrapper: (typeof wrappers)[number], label: string) { return wrapper.findAll('button').find(button => button.text() === label || button.attributes('aria-label') === label + ' domain')! }
function defaults(url: string) {
  if (url.startsWith('/api/v1/plugins?')) return [plugin()]
  if (url.includes('/workflow-templates?')) return { templates: [workflow().summary] }
  if (url.includes('/workflow-templates/')) return workflow()
  if (url.startsWith('/api/v1/resources?')) return [{ id: 1, plugin_slug: 'engineering', key: 'engineering-decision', name: 'Decision', ui_schema_json: { summary_fields: ['decision'] } }, { id: 2, plugin_slug: 'engineering', key: 'engineering-evidence', name: 'Evidence', ui_schema_json: { summary_fields: ['decision'] } }]
  return page([])
}
describe('Plugin domain', () => {
  beforeEach(() => { client.apiFetch.mockReset().mockImplementation(async (url: string) => defaults(url)) })
  afterEach(() => { wrappers.forEach(wrapper => wrapper.unmount()); wrappers.length = 0; document.body.innerHTML = '' })

  it('recovers an unavailable workflow list at its section and previews only the matching contract', async () => {
    let failed = true
    client.apiFetch.mockImplementation(async (url: string) => {
      if (url.includes('/workflow-templates?') && failed) throw new ApiError('Unavailable', 503, {})
      if (url.includes('/workflow-templates/')) return workflow()
      return defaults(url)
    })
    const { wrapper } = await open()
    const section = wrapper.get('section[aria-label="Workflows"]')
    expect(section.text()).toContain('Workflow list unavailable')
    failed = false
    await section.get('button').trigger('click')
    await flushPromises()
    expect(section.text()).toContain('Prepare')
    expect(section.text()).toContain('Check')
    expect(section.find('a[href$="/workflows/engineering.tracked-delivery"]').exists()).toBe(true)
  })

  it.each([401, 403, 404])('consumes shared HTTP %s invalidation and fences a pending list across recovery', async status => {
    const { wrapper } = await open()
    const catalog = useStackOsCatalogStore()
    let resolve!: (value: unknown) => void
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/workflow-templates?')
      ? new Promise(value => { resolve = value }) : defaults(url))
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.get('.domain-workflows').text()).toContain('Tracked delivery')
    client.apiFetch.mockRejectedValue(new ApiError('Denied', status, { detail: 'Shared catalog denied' }))
    await catalog.refreshPlugins(1); await flushPromises()
    expect(wrapper.find('.domain-workflows').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'LibraryBrowser' }).exists()).toBe(false)
    expect(wrapper.text()).toContain('Shared catalog denied')
    client.apiFetch.mockImplementation(async (url: string) => defaults(url))
    await catalog.refreshPlugins(1)
    resolve({ templates: [{ ...workflow().summary, name: 'Obsolete late workflow' }] }); await flushPromises()
    expect(wrapper.text()).not.toContain('Obsolete late workflow')
    expect(wrapper.find('.domain-workflows').exists()).toBe(false)
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.get('.domain-workflows').text()).toContain('Tracked delivery')
  })

  it('does not restore old rows or the drawer after a denied plugin scope is reauthorized', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    const { wrapper } = await open()
    await button(wrapper, 'Saved information').trigger('click')
    await wrapper.get('[data-source="resource_record:1"]').trigger('click')
    expect(document.body.querySelector('[role="dialog"]')).not.toBeNull()
    const catalog = useStackOsCatalogStore()
    client.apiFetch.mockRejectedValue(new ApiError('Denied', 403, { detail: 'Catalog denied' }))
    await catalog.refreshPlugins(1)
    await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    client.apiFetch.mockImplementation(async (url: string) => {
      if (url.includes('/resource-records?')) throw new ApiError('Temporary', 503, { detail: 'Records failed' })
      return defaults(url)
    })
    await button(wrapper, 'Retry').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Records failed')
    expect(wrapper.find('[data-source="resource_record:1"]').exists()).toBe(false)
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
  })

  it('clears a denied workflow list while retaining saved content, then recovers on retry', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    const { wrapper } = await open()
    const saved = wrapper.get('[data-source="resource_record:1"]').element
    client.apiFetch.mockImplementation(async (url: string) => {
      if (url.includes('/workflow-templates?')) throw new ApiError('Denied', 403, { detail: 'Workflow list denied' })
      return url.includes('/resource-records?') ? page([record(1)]) : defaults(url)
    })
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.find('.domain-workflows').exists()).toBe(false)
    expect(wrapper.get('[data-source="resource_record:1"]').element).toBe(saved)
    expect(wrapper.text()).toContain('Workflow list denied')
    expect(wrapper.text()).not.toContain('No workflows available')
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    await button(wrapper, 'Retry').trigger('click'); await flushPromises()
    expect(wrapper.get('.domain-workflows').text()).toContain('Tracked delivery')
    expect(wrapper.get('[data-source="resource_record:1"]').element).toBe(saved)
  })

  it.each(['catalog', 'list'])('keeps transient %s errors in the reserved disclosure and preserves accepted content', async source => {
    const { wrapper } = await open()
    const workflows = wrapper.get('.domain-workflows').element
    client.apiFetch.mockImplementation(async (url: string) => {
      if (source === 'catalog' ? url.startsWith('/api/v1/plugins?') : url.includes('/workflow-templates?')) throw new ApiError('Temporary', 503, { detail: 'Temporary domain outage' })
      return defaults(url)
    })
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.get('.domain-workflows').element).toBe(workflows)
    const status = wrapper.get('[data-domain-status]')
    expect(status.text()).toContain('Domain reads need refresh')
    expect((status.get('details').element as HTMLDetailsElement).open).toBe(false)
    expect(status.text()).toContain('Temporary domain outage')
  })

  it('retains accepted-empty workflow text after a transient list error', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/workflow-templates?') ? { templates: [] } : defaults(url))
    const { wrapper } = await open()
    const empty = wrapper.findAll('p').find(p => p.text() === 'No workflows available for this domain.')!.element
    client.apiFetch.mockImplementation(async (url: string) => {
      if (url.includes('/workflow-templates?')) throw new Error('List outage')
      return defaults(url)
    })
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(empty.isConnected).toBe(true)
  })

  it('uses layout-shaped initial placeholders and clears them on unavailable metadata', async () => {
    let reject!: (error: Error) => void
    client.apiFetch.mockReturnValue(new Promise((_resolve, fail) => { reject = fail }))
    const { wrapper } = await open()
    expect(wrapper.get('[aria-label="Loading domain"]').findAll('.ui-skeleton').length).toBeGreaterThan(3)
    expect(wrapper.find('.domain-workflows').exists()).toBe(false)
    reject(new Error('Catalog unavailable')); await flushPromises()
    expect(wrapper.find('[aria-label="Loading domain"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Catalog unavailable')
    expect(wrapper.text()).not.toContain('No workflows available')
  })

  it('offers setup and scoped Library destinations on a direct integration-only route', async () => {
    client.apiFetch.mockImplementation(async () => [{ ...plugin('publishing'), manifest_json: {} }])
    const { wrapper, router } = await open('/projects/2/plugins/publishing')
    expect(wrapper.text()).not.toContain('does not declare a domain page')
    expect(wrapper.find('section[aria-label="Workflows"]').exists()).toBe(false)
    const links = wrapper.findAll('a')
    expect(links.map(link => [link.text(), link.attributes('href')])).toEqual([
      ['Back to Plugins', '/projects/2/plugins'],
      ['Manage connections', '/projects/2/connections?section=services'],
      ['Browse services', '/projects/2/plugins?plugin=publishing'],
      ['Saved information', '/projects/2/library?tab=saved&plugin=publishing'],
      ['Files', '/projects/2/library?tab=files&plugin=publishing'],
    ])
    expect(client.apiFetch.mock.calls.some(([url]) => /workflow-templates|resource-records|artifacts/.test(url))).toBe(false)
    await links[3]!.trigger('click'); await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/projects/2/library?tab=saved&plugin=publishing')
  })

  it('keeps declared empty sections, omits unsupported workflows and blocks disabled/missing plugins', async () => {
    const { wrapper, router } = await open()
    expect(wrapper.findAll('section[aria-label]').map(section => section.attributes('aria-label'))).toEqual(['Workflows', 'Saved information', 'Files'])
    expect(wrapper.text()).toContain('No saved information saved for this domain.')
    expect(wrapper.find('a[href$="/workflows/engineering.tracked-delivery"]').exists()).toBe(true)
    client.apiFetch.mockImplementation(async (url: string) => url.startsWith('/api/v1/plugins?') ? [plugin('publishing', ['saved', 'files'])] : defaults(url))
    await router.push('/projects/1/plugins/publishing'); await flushPromises()
    expect(wrapper.find('section[aria-label="Workflows"]').exists()).toBe(false)
    expect(client.apiFetch.mock.calls.some(([url]) => url.includes('workflow-templates?plugin_slug=publishing'))).toBe(false)
    client.apiFetch.mockImplementation(async () => [plugin('publishing', ['saved'], false)])
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('disabled for this project')
    expect(wrapper.find('section').exists()).toBe(false)
    await router.push('/projects/1/plugins/missing'); await flushPromises()
    expect(wrapper.text()).toContain('unavailable for this project')
  })

  it('retains source identity, distinct resource types, paging and selection on refresh', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?')
      ? url.includes('after=50') ? page([record(51, 'engineering-evidence')]) : page([record(1), record(2, 'engineering-evidence')], 50) : defaults(url))
    const { wrapper } = await open()
    await wrapper.get('#cs-tab-saved').trigger('click')
    const section = wrapper.get('section[aria-label="Saved information"]')
    expect(section.text()).toContain('Decision'); expect(section.text()).toContain('Evidence')
    await button(wrapper, 'Load more Saved information').trigger('click'); await flushPromises()
    await wrapper.get('[data-source="resource_record:51"]').trigger('keydown', { key: 'Enter' }); await flushPromises()
    expect(document.body.textContent).toContain('Exact saved decision 51')
    const disclosure = document.body.querySelector('.ui-sidepanel__body details') as HTMLDetailsElement
    disclosure.open = true
    document.body.querySelector('.ui-sidepanel__body')!.scrollTop = 90
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(document.body.textContent).toContain('Exact saved decision 51')
    expect(client.apiFetch.mock.calls.filter(([url]) => url.includes('/resource-records?') && !url.includes('after='))).toHaveLength(2)
    expect(client.apiFetch.mock.calls.filter(([url]) => url.includes('/artifacts?'))).toHaveLength(2)
    expect((document.body.querySelector('.ui-sidepanel__body details') as HTMLDetailsElement).open).toBe(true)
    expect(document.body.querySelector('.ui-sidepanel__body')!.scrollTop).toBe(90)
    expect(wrapper.find('[data-source="resource_record:51"]').exists()).toBe(true)
    expect(client.apiFetch.mock.calls.filter(([url]) => url.includes('/resource-records?')).every(([url]) => url.includes('plugin_slug=engineering'))).toBe(true)
    expect(wrapper.findAll('a').filter(a => a.text().startsWith('Open in Library')).map(a => a.attributes('href'))).toEqual(['/projects/1/library?tab=saved&plugin=engineering', '/projects/1/library?tab=files&plugin=engineering'])
  })

  it('uses the full workflow name as the focused link in the current project and domain', async () => {
    const title = 'A long workflow title '.repeat(12).trim()
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/workflow-templates?')
      ? { templates: [{ ...workflow('engineering.review / exact').summary, name: title }] } : defaults(url))
    const { wrapper, router } = await open('/projects/2/plugins/engineering')
    const row = wrapper.get('.domain-workflow')
    const link = row.get('a')
    expect(link.text()).toBe(title)
    expect(link.attributes('title')).toBe(title)
    expect(link.attributes('href')).toBe('/projects/2/plugins/engineering/workflows/engineering.review%20%2F%20exact')
    expect(link.classes()).toContain('focus-ring')
    expect(row.findAll('a')).toHaveLength(1)
    expect(row.text()).not.toContain('View workflow')
    ;(link.element as HTMLAnchorElement).focus()
    expect(document.activeElement).toBe(link.element)
    await link.trigger('click'); await flushPromises()
    expect(router.currentRoute.value.params.templateKey).toBe('engineering.review / exact')
  })

  it('keeps selected structured domain details and type labels while schemas refresh or fail', async () => {
    let slow = false
    let reject!: (error: Error) => void
    client.apiFetch.mockImplementation((url: string) => {
      if (url.startsWith('/api/v1/resources?')) return slow ? new Promise((_resolve, fail) => { reject = fail })
        : Promise.resolve([{ id: 1, plugin_slug: 'engineering', key: 'engineering-decision', name: 'Approved decisions', ui_schema_json: { summary_fields: ['decision'] } }])
      return Promise.resolve(url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    })
    const { wrapper } = await open()
    await wrapper.get('#cs-tab-saved').trigger('click')
    await wrapper.get('[data-source="resource_record:1"]').trigger('click'); await flushPromises()
    const facts = document.body.querySelector('[aria-label="Saved content"]')!
    const disclosure = document.body.querySelector('.ui-sidepanel__body details') as HTMLDetailsElement
    disclosure.open = true
    slow = true
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(document.body.querySelector('[aria-label="Saved content"]')).toBe(facts)
    expect(wrapper.text()).toContain('Approved decisions')
    reject(new Error('Schema refresh failed')); await flushPromises()
    expect(document.body.querySelector('[aria-label="Saved content"]')).toBe(facts)
    expect(facts.textContent).toContain('Exact saved decision 1')
    expect(disclosure.open).toBe(true)
    expect(wrapper.text()).toContain('Showing last accepted labels and fields')
    slow = false
    await button(wrapper, 'Retry field descriptions').trigger('click'); await flushPromises()
    expect(document.body.querySelector('[aria-label="Saved content"]')).toBe(facts)
  })

  it('retains the workflow list during a compatible delayed refresh', async () => {
    const { wrapper } = await open()
    let resolve!: (value: unknown) => void
    client.apiFetch.mockImplementation((url: string) => url.includes('/workflow-templates?') ? new Promise(value => { resolve = value }) : Promise.resolve(defaults(url)))
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    expect(wrapper.get('section[aria-label="Workflows"]').text()).toContain('Tracked delivery')
    expect(wrapper.text()).not.toContain('No workflows available')
    resolve({ templates: [workflow().summary] }); await flushPromises()
  })

  it.each(['Enter', ' '])('retains source inspection after %j default activation when focus enters the drawer', async key => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    const { wrapper } = await open()
    await wrapper.get('#cs-tab-saved').trigger('click')
    const opener = wrapper.get('[data-source="resource_record:1"]').element as HTMLButtonElement
    opener.focus()
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
    opener.dispatchEvent(event)
    await flushPromises()
    // JSDOM does not synthesize button defaults. Reproduce the uncancelled
    // default click caught by native browser QA after the drawer moves focus.
    const close = document.body.querySelector<HTMLButtonElement>('button[aria-label="Close panel"]')!
    expect(document.activeElement).toBe(close)
    if (!event.defaultPrevented) (document.activeElement as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain('Exact saved decision 1')
    expect(event.defaultPrevented).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(document.activeElement).toBe(opener)
  })

  it('keeps query-only navigation local and clears filtered-out selection through both controls', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1), record(2, 'engineering-evidence')]) : defaults(url))
    const { wrapper, router } = await open()
    expect(client.apiFetch.mock.calls.filter(([url]) => url.includes('/resource-records?'))).toHaveLength(1)
    expect(client.apiFetch.mock.calls.filter(([url]) => url.includes('/artifacts?'))).toHaveLength(1)
    await wrapper.get('#cs-tab-saved').trigger('click')
    await wrapper.get('[data-source="resource_record:1"]').trigger('click'); await flushPromises()
    const calls = client.apiFetch.mock.calls.length
    await router.push('/projects/1/plugins/engineering?inspection=retained'); await flushPromises()
    expect(client.apiFetch.mock.calls).toHaveLength(calls)
    expect(document.body.textContent).toContain('Exact saved decision 1')
    wrapper.findAllComponents({ name: 'UiSelect' }).find(select => select.attributes('aria-label') === 'Type' || select.find('[aria-label="Type"]').exists())!.vm.$emit('update:modelValue', 'engineering-evidence'); await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.findAll('a').some(a => a.attributes('href')?.includes('type=engineering-evidence'))).toBe(true)
    await wrapper.get('[data-source="resource_record:2"]').trigger('click'); await flushPromises()
    await wrapper.get('input[placeholder="Search saved information"]').setValue('no match'); await flushPromises()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(wrapper.text()).toContain('No matches')
  })

  it('ignores a delayed workflow list after domain navigation and reloads the prior domain on back', async () => {
    let resolve!: (value: unknown) => void
    client.apiFetch.mockImplementation((url: string) => {
      if (url.startsWith('/api/v1/plugins?')) return Promise.resolve([plugin(), plugin('publishing', ['saved', 'files'])])
      if (url.includes('workflow-templates?plugin_slug=engineering')) return new Promise(value => { resolve = value })
      return Promise.resolve(defaults(url))
    })
    const { wrapper, router } = await open()
    const finishOldList = resolve
    await router.push('/projects/1/plugins/publishing'); await flushPromises()
    finishOldList({ templates: [workflow().summary] }); await flushPromises()
    expect(wrapper.get('h1').text()).toBe('publishing')
    expect(wrapper.find('section[aria-label="Workflows"]').exists()).toBe(false)
    router.back(); await flushPromises()
    resolve({ templates: [workflow().summary] }); await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Engineering')
    expect(wrapper.get('section[aria-label="Workflows"]').text()).toContain('Tracked delivery')
  })

  it('keeps the current domain and selection when a later navigation guard cancels a scope change', async () => {
    client.apiFetch.mockImplementation(async (url: string) => url.includes('/resource-records?') ? page([record(1)]) : defaults(url))
    const { wrapper, router } = await open()
    await wrapper.get('#cs-tab-saved').trigger('click')
    await wrapper.get('[data-source="resource_record:1"]').trigger('click'); await flushPromises()
    const calls = client.apiFetch.mock.calls.length
    router.beforeResolve(to => !to.path.endsWith('/publishing'))
    await router.push('/projects/1/plugins/publishing'); await flushPromises()
    expect(router.currentRoute.value.params.pluginSlug).toBe('engineering')
    expect(client.apiFetch.mock.calls).toHaveLength(calls)
    expect(wrapper.get('h1').text()).toBe('Engineering')
    expect(document.body.textContent).toContain('Exact saved decision 1')
  })

  it('shows failed reads, retries the section, scopes types and Library links, and rejects late project data', async () => {
    let fail = true
    let resolve!: (value: unknown) => void
    client.apiFetch.mockImplementation(async (url: string) => {
      if (url.includes('/resource-records?')) {
        if (url.includes('/projects/2/')) return page([record(2, 'engineering-evidence', 2)])
        if (fail) { fail = false; throw new Error('Records unavailable') }
        return page([record(1)])
      }
      return defaults(url)
    })
    const { wrapper, router } = await open()
    expect(wrapper.text()).toContain('Records unavailable')
    expect(wrapper.text()).not.toContain('No saved information saved')
    await button(wrapper, 'Retry Saved information').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-source="resource_record:1"]').exists()).toBe(true)
    const select = wrapper.findAllComponents({ name: 'UiSelect' }).find(select => select.attributes('aria-label') === 'Type' || select.find('[aria-label="Type"]').exists())!
    select.vm.$emit('update:modelValue', 'engineering-decision'); await flushPromises()
    expect(wrapper.find('a[href*="type=engineering-decision"]').exists()).toBe(true)
    client.apiFetch.mockImplementation((url: string) => url.includes('/projects/1/resource-records?') ? new Promise(value => { resolve = value }) : Promise.resolve(url.includes('/projects/2/resource-records?') ? page([record(2, 'engineering-evidence', 2)]) : defaults(url)))
    await button(wrapper, 'Refresh').trigger('click'); await flushPromises()
    await router.push('/projects/2/plugins/engineering'); await flushPromises()
    resolve(page([record(99)])); await flushPromises()
    expect(wrapper.find('[data-source="resource_record:99"]').exists()).toBe(false)
    expect(wrapper.find('[data-source="resource_record:2"]').exists()).toBe(true)
  })
})
