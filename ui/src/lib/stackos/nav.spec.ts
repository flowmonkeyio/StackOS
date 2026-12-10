// @vitest-environment node
import { describe, expect, it } from 'vitest'
import type { SchemaPluginOut } from '@/api'
import { coreNavSections, isStackOsNavItemActive, pluginContributionSections, projectNavSections } from './nav'

function plugin(slug: string, order = 10, enabled = true): SchemaPluginOut {
  return { id: 1, created_at: '', updated_at: '', description: '', source: 'builtin', version: '0.1.0', slug, name: slug === 'finance' ? 'Finance Operations' : slug, enabled_for_project: enabled,
    manifest_json: { display_order: order, ui: { page: { sections: ['workflows', 'saved', 'files'] }, nav: { section: slug, items: [{ label: 'Data', to: `resources?plugin_slug=${slug}` }, { label: 'Workflows', to: `workflow-templates?plugin_slug=${slug}` }] } } },
  } as SchemaPluginOut
}

describe('project navigation', () => {
  it('keeps Home selected only for its bounded setup child', () => {
    const home = coreNavSections(7)[0]!.items[0]!
    expect(isStackOsNavItemActive(home, '/projects/7/setup')).toBe(true)
    expect(isStackOsNavItemActive(home, '/projects/7/tasks')).toBe(false)
    expect(isStackOsNavItemActive(home, '/projects/8/setup')).toBe(false)
  })
  it.each([null, false, true])('keeps one Finance entry for project enablement %s while preserving other plugin defaults', (enabled) => {
    const finance = { ...plugin('finance'), enabled_for_project: enabled }
    const engineering = { ...plugin('engineering'), enabled_for_project: null }
    const financeEntries = projectNavSections(7, [finance, engineering])
      .flatMap(section => section.items).filter(item => item.to === '/projects/7/finance')
    expect(financeEntries).toHaveLength(1)
    expect(financeEntries[0]).toMatchObject({ key: 'finance', label: 'Finance' })
    expect(pluginContributionSections(7, [finance, engineering])[0]!.items.map(item => item.key))
      .toEqual(['plugin-engineering'])
  })
  it('connects the primary and Setup destinations without category pages', () => {
    const sections = coreNavSections(7)
    expect(sections.map(section => section.items.map(item => [item.label, item.to]))).toEqual([
      [['Home', '/projects/7'], ['Work', '/projects/7/tasks'], ['Automations', '/projects/7/schedules'], ['Library', '/projects/7/library'], ['Finance', '/projects/7/finance']],
      [['Connections', '/projects/7/connections'], ['Spend', '/projects/7/cost-budget'], ['Agents', '/projects/7/agents'], ['Plugins', '/projects/7/plugins']],
    ])
  })
  it('omits standalone-only Agents navigation in server mode', () => {
    const sections = projectNavSections(7, [plugin('seo')], { serverMode: true })
    const setupItems = sections.find(section => section.key === 'setup')!.items
    expect(setupItems.map(item => item.key)).toEqual(['connections', 'cost-budget', 'plugins'])
  })
  it('normalizes enabled legacy contributions to direct domains without duplicating Finance', () => {
    const sections = projectNavSections(7, [plugin('agency', 19), plugin('support', 15), plugin('finance', 18), plugin('engineering'), plugin('seo', 60, false)])
    expect(sections.map(section => section.key)).toEqual(['project', 'setup', 'domains'])
    expect(sections[2]!.items.map(item => item.to)).toEqual([
      '/projects/7/plugins/engineering', '/projects/7/plugins/support', '/projects/7/plugins/agency',
    ])
    expect(sections[2]!.items).toHaveLength(3)
  })
  it('does not create domains for provider-only packages without a declared page or navigation', () => {
    expect(pluginContributionSections(7, [{ ...plugin('transport'), manifest_json: {} }])).toEqual([])
  })
  it('requires a supported page section; section labels and links alone cannot create a page', () => {
    const plugins = [
      { ...plugin('section-only'), manifest_json: { ui: { nav: { section: 'Integration' } } } },
      { ...plugin('link-only'), manifest_json: { ui: { nav: { items: [{ to: 'plugins/link-only' }] } } } },
      { ...plugin('empty'), manifest_json: { ui: { page: { sections: [] } } } },
      { ...plugin('unsupported'), manifest_json: { ui: { page: { sections: ['unknown'] } } } },
      { ...plugin('finance'), manifest_json: { ui: { nav: { items: [{ to: 'finance' }] } } } },
      { ...plugin('records'), manifest_json: { ui: { page: { sections: ['saved', 'files'] } } } },
      { ...plugin('workflow-only', 20), manifest_json: { display_order: 20, ui: { page: { sections: ['workflows'] } } } },
      plugin('disabled', 30, false),
    ] as SchemaPluginOut[]
    const items = pluginContributionSections(7, plugins)[0]!.items
    expect(items.map(item => item.to)).toEqual(['/projects/7/plugins/workflow-only', '/projects/7/plugins/records'])
  })
  it('keeps domain selection on workflow details and Library selection on filtered records', () => {
    expect(isStackOsNavItemActive({ to: '/projects/7/plugins/seo', matchPrefix: true }, '/projects/7/plugins/seo/workflows/seo.audit')).toBe(true)
    expect(isStackOsNavItemActive({ to: '/projects/7/plugins' }, '/projects/7/plugins/seo')).toBe(false)
    expect(isStackOsNavItemActive({ to: '/projects/7/library' }, '/projects/7/library', { plugin: 'seo', item: 'resource_record:42' })).toBe(true)
    expect(isStackOsNavItemActive({ to: '/projects/7/plugins/seo', matchPrefix: true }, '/projects/7/plugins/seo-other')).toBe(false)
  })
})
