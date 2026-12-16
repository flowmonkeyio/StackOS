import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'

import CatalogTable from './CatalogTable.vue'
import { buildProviderDirectory, type PluginDirectoryItem } from './viewModel'

describe('CatalogTable', () => {
  enableAutoUnmount(afterEach)
  const connectionsHref = '/projects/7/connections?section=services'
  function open(item: PluginDirectoryItem) {
    return mount(CatalogTable, {
      props: {
        projectId: 7, connectionsHref, plugins: [item], providers: buildProviderDirectory([item]),
        services: false, checking: false, availabilityError: false, readAt: null,
      },
      global: { stubs: { teleport: true } },
    })
  }

  it.each([null, false, true])('renders effective enablement %s without activation controls', async (enabled) => {
    const item = directoryItem(0)
    item.plugin.enabled_for_project = enabled
    const wrapper = open(item)
    expect(wrapper.get('tr .status').text()).toBe(enabled === false ? 'Disabled' : 'Enabled')
    expect(wrapper.findAll('button').map(button => button.attributes('data-trigger'))).toEqual(['identity', 'details'])
    await wrapper.get('[data-trigger="details"]').trigger('click')
    expect(wrapper.text().includes('Services are unavailable while this plugin is disabled.')).toBe(enabled === false)
    expect(wrapper.text().includes('No services required.')).toBe(enabled !== false)
    expect(wrapper.findAll('button').some(button => /^(Enable|Disable)\b/.test(button.text()))).toBe(false)
  })

  it.each([null, false, true])('shows actual Finance enablement %s and a scoped next action', enabled => {
    const item = directoryItem(0)
    item.plugin.slug = 'finance'
    item.plugin.enabled_for_project = enabled
    const wrapper = open(item)
    expect(wrapper.text()).toContain(enabled === true ? 'Enabled' : enabled === false ? 'Disabled' : 'Setup required')
    expect(wrapper.get('a').attributes('href')).toBe('/projects/7/finance')
    expect(wrapper.get('a').text()).toBe('Open Finance')
    expect(wrapper.findAll('button').map(button => button.attributes('data-trigger'))).toEqual(['identity', 'details'])
  })

  it('previews service marks and inspects every service in the same scoped drawer', async () => {
    const wrapper = open(directoryItem(5))
    const trigger = wrapper.get('[data-trigger="services"]')
    expect(trigger.text()).toBe('5 services')
    expect(trigger.attributes('aria-label')).toBe('View 5 services for SEO')
    expect(wrapper.get('.logos').attributes('aria-hidden')).toBe('true')
    expect(wrapper.findAll('.logos svg')).toHaveLength(3)
    expect(wrapper.get('.logos').element.children).toHaveLength(3)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    await wrapper.get('[data-trigger="identity"]').trigger('click')
    expect(wrapper.findAll('ul[aria-label="Service availability"] li')).toHaveLength(5)
    expect(wrapper.get('ul[aria-label="Service availability"]').text()).toContain('Provider 5')
    await wrapper.get('[data-service="provider-5"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('seo.provider-5')
    await wrapper.findAll('button').find(button => button.text() === 'Back to SEO')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === 'View services')!.trigger('click')
    expect(wrapper.emitted('showServices')).toEqual([['seo', 'identity', 0]])
  })

  it('omits service navigation when a plugin supplies no services', async () => {
    const wrapper = open(directoryItem(0))
    expect(wrapper.find('[data-trigger="services"]').exists()).toBe(false)
    await wrapper.get('[data-trigger="details"]').trigger('click')
    expect(wrapper.text()).toContain('No services required.')
    expect(wrapper.text()).not.toContain('View services')
    expect(wrapper.text()).not.toContain('Ready')
  })

  it.each([true, false])('keeps enablement %s independent of each real service state', async (enabled) => {
    const item = directoryItem(5)
    item.plugin.enabled_for_project = enabled
    item.integrations = ['connected', 'not_connected', 'partially_available', 'repair_required', 'unknown'].map((state, index) => ({
      plugin_slug: 'seo', provider_key: `provider-${index + 1}`, state,
      total_action_count: 5, executable_action_count: 0, hidden_action_count: 0,
    }))
    const wrapper = open(item)
    expect(wrapper.text()).toContain(enabled ? 'Enabled' : 'Disabled')
    const visibleRepair = wrapper.findAll('a')
    expect(visibleRepair).toHaveLength(1)
    expect(visibleRepair[0]?.attributes('href')).toBe(connectionsHref)
    expect(visibleRepair[0]?.text()).toContain('Account repair required')
    await wrapper.get('[data-trigger="details"]').trigger('click')
    const states = wrapper.get('ul[aria-label="Service availability"]').text()
    for (const label of ['Connected', 'Not connected', 'Partially available', 'Account repair required', 'Unknown']) {
      expect(states).toContain(label)
    }
    expect(wrapper.text()).not.toContain('Ready')
  })
})

function directoryItem(providerCount: number): PluginDirectoryItem {
  return {
    plugin: {
      slug: 'seo',
      name: 'SEO',
      description:
        'A deliberately long plugin description that wraps across several lines while the provider region remains aligned with adjacent rows.',
      version: '1.0.0',
      source: 'builtin',
      enabled_for_project: true,
    },
    providers: Array.from({ length: providerCount }, (_, index) => ({
      id: index + 1,
      key: `provider-${index + 1}`,
      name: `Provider ${index + 1}`,
      plugin_slug: 'seo', auth_type: 'none',
    })),
    actions: [],
    capabilities: [],
    integrations: [],
    searchText: '',
  } as unknown as PluginDirectoryItem
}
