import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import PluginDirectoryCard from './PluginDirectoryCard.vue'
import type { PluginDirectoryItem } from './viewModel'

describe('PluginDirectoryCard', () => {
  const connectionsHref = '/projects/1/connections?section=services'
  it.each([null, false, true])('renders effective enablement %s without activation controls', (enabled) => {
    const item = directoryItem(0)
    item.plugin.enabled_for_project = enabled
    const wrapper = mount(PluginDirectoryCard, { props: { item, connectionsHref } })
    expect(wrapper.text()).toContain(enabled === false ? 'Disabled' : 'Enabled')
    expect(wrapper.text().includes('Services are unavailable while this plugin is disabled.')).toBe(enabled === false)
    expect(wrapper.text().includes('No services required.')).toBe(enabled !== false)
    expect(wrapper.find('button').exists()).toBe(false)
  })


  it.each([null, false, true])('shows actual Finance enablement %s and a scoped next action', (enabled) => {
    const item = directoryItem(0)
    item.plugin.slug = 'finance'
    item.plugin.enabled_for_project = enabled
    const wrapper = mount(PluginDirectoryCard, { props: { item, connectionsHref, projectId: 7 } })
    expect(wrapper.text()).toContain(enabled === true ? 'Enabled' : enabled === false ? 'Disabled' : 'Setup required')
    expect(wrapper.get('a').attributes('href')).toBe('/projects/7/finance')
    expect(wrapper.get('a').text()).toBe('Open Finance')
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('previews services and lets the operator inspect the complete catalog details', async () => {
    const wrapper = mount(PluginDirectoryCard, { props: { item: directoryItem(5), connectionsHref } })

    expect(wrapper.get('ul[aria-label="SEO services"]').text()).toContain('+1 more')
    expect(wrapper.findAll('ul[aria-label="SEO services"] li')).toHaveLength(5)
    expect(wrapper.get('details').attributes('open')).toBeUndefined()
    expect(wrapper.get('ul[aria-label="Service availability"]').text()).toContain('Provider 5')
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('showProviders')).toEqual([[]])
  })

  it('omits service navigation when a plugin supplies no services', () => {
    const wrapper = mount(PluginDirectoryCard, { props: { item: directoryItem(0), connectionsHref } })

    expect(wrapper.text()).toContain('No services required.')
    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Ready')
  })

  it.each([true, false])('keeps enablement %s independent of each real service state', (enabled) => {
    const item = directoryItem(5)
    item.plugin.enabled_for_project = enabled
    item.integrations = ['connected', 'not_connected', 'partially_available', 'repair_required', 'unknown'].map((state, index) => ({
      plugin_slug: 'seo', provider_key: `provider-${index + 1}`, state,
      total_action_count: 5, executable_action_count: 0, hidden_action_count: 0,
    }))
    const wrapper = mount(PluginDirectoryCard, { props: { item, connectionsHref } })
    expect(wrapper.text()).toContain(enabled ? 'Enabled' : 'Disabled')
    const states = wrapper.get('ul[aria-label="Service availability"]').text()
    for (const label of ['Connected', 'Not connected', 'Partially available', 'Account repair required', 'Unknown']) {
      expect(states).toContain(label)
    }
    expect(wrapper.text()).not.toContain('Ready')
    const visibleRepair = wrapper.findAll('a').filter((link) => !link.element.closest('details'))
    expect(visibleRepair).toHaveLength(1)
    expect(visibleRepair[0]?.attributes('href')).toBe(connectionsHref)
    expect(wrapper.findAll('.ui-badge').filter((badge) => !badge.element.closest('details')).map((badge) => badge.text())).toContain('Account repair required')
  })

  it('freezes the toggle button label while busy even when plugin enablement updates mid-refresh', async () => {
    const disabledItem = directoryItem(0)
    disabledItem.plugin.enabled_for_project = false
    const wrapper = mount(PluginDirectoryCard, {
      props: {
        item: disabledItem,
        projectId: 7,
        connectionsHref,
        serverMode: true,
        toggling: false,
      },
    })
    const btn = () => wrapper.get('[data-plugin-toggle]')
    expect(btn().text()).toBe('Enable')
    expect(btn().attributes('aria-label')).toBe('Enable SEO')

    await btn().trigger('click')
    expect(wrapper.emitted('toggleEnabled')).toEqual([[true]])

    const enabledItem = directoryItem(0)
    enabledItem.plugin.enabled_for_project = true
    await wrapper.setProps({ item: enabledItem, toggling: true, togglingAction: 'enable' })
    expect(btn().attributes('aria-busy')).toBe('true')
    expect(btn().text()).toBe('Enable')
    expect(btn().attributes('aria-label')).toBe('Enable SEO')

    await wrapper.setProps({ item: enabledItem, toggling: false, togglingAction: undefined })
    expect(btn().attributes('aria-busy')).toBeUndefined()
    expect(btn().text()).toBe('Disable')
    expect(btn().attributes('aria-label')).toBe('Disable SEO')
  })
})

function directoryItem(providerCount: number): PluginDirectoryItem {
  return {
    plugin: {
      slug: 'seo',
      name: 'SEO',
      description:
        'A deliberately long plugin description that wraps across several lines while the provider region remains aligned with adjacent cards.',
      version: '1.0.0',
      source: 'builtin',
      enabled_for_project: true,
    },
    providers: Array.from({ length: providerCount }, (_, index) => ({
      id: index + 1,
      key: `provider-${index + 1}`,
      name: `Provider ${index + 1}`,
      plugin_slug: 'seo',
    })),
    actions: [],
    capabilities: [],
    integrations: [],
    searchText: '',
  } as unknown as PluginDirectoryItem
}
