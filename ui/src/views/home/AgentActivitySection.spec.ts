import { describe, expect, it } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import AgentActivitySection from './AgentActivitySection.vue'
import { localActivityFilters, type ActivityGroup } from '@/lib/agentActivity'
import { agentStatsFixture, groupedAgentStatsFixture } from './agentStatsFixtures'

function render(summary = agentStatsFixture(), extra = {}) {
  return mount(AgentActivitySection, { props: { summary, loading: false, error: null, filters: localActivityFilters(), ...extra }, global: { stubs: { AgentActivityChart: true, DeliveryTrendChart: true } } })
}
describe('Shared Home usage', () => {
  it('returns focus after a denied open breakdown and successful retry without pulling it out of other work', async () => {
    const wrapper = mount(AgentActivitySection, {
      attachTo: document.body,
      props: { summary: agentStatsFixture(), loading: false, error: null, filters: localActivityFilters() },
      global: { stubs: { AgentActivityChart: true, DeliveryTrendChart: true } },
    })
    const outside = document.body.appendChild(document.createElement('button'))
    try {
      const trigger = wrapper.findAll('button').find(item => item.text() === 'Breakdown')!
      trigger.element.focus()
      await trigger.trigger('click')
      await flushPromises()
      document.querySelector<HTMLInputElement>('[role="dialog"] input')!.focus()
      await wrapper.setProps({ summary: null, error: 'Access denied' })
      await flushPromises()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      const retry = wrapper.get<HTMLButtonElement>('[role="alert"] button')
      expect(document.activeElement === retry.element).toBe(true)
      await retry.trigger('click')
      await wrapper.setProps({ loading: true })
      await retry.trigger('click')
      expect(wrapper.emitted('retry')).toHaveLength(1)
      await wrapper.setProps({ summary: agentStatsFixture(), loading: false, error: null })
      await flushPromises()
      expect(document.activeElement === wrapper.get('h2').element).toBe(true)
      outside.focus()
      await wrapper.setProps({ summary: null, error: 'Access denied' })
      await flushPromises()
      expect(document.activeElement === outside).toBe(true)
    } finally {
      outside.remove()
      wrapper.unmount()
    }
  })
  it('quietly marks retained data while updating without replacing the chart or moving focus', async () => {
    const wrapper = render()
    const chart = wrapper.getComponent({ name: 'AgentActivityChart' }).element
    const sections = () => [...wrapper.element.children].map(child => child.className)
    const settled = sections()
    const grouping = wrapper.findAll('button').find(item => item.text() === 'Model')!
    await grouping.trigger('focus')
    for (let i = 0; i < 3; i++) {
      await wrapper.setProps({ loading: true })
      expect(wrapper.text()).not.toMatch(/Refreshing|Loading/)
      expect(wrapper.get('.agent-activity__heading [role="status"]').text()).toContain('Updating usage')
      expect(sections()).toEqual(settled)
      expect(wrapper.getComponent({ name: 'AgentActivityChart' }).element).toBe(chart)
      await wrapper.setProps({ loading: false, summary: agentStatsFixture() })
      expect(sections()).toEqual(settled)
    }
    wrapper.unmount()
  })
  it('passes one accepted aggregate unchanged to all six widgets and token chart', () => {
    const fixture = agentStatsFixture()
    const wrapper = render(fixture)
    const trends = wrapper.findAllComponents({ name: 'DeliveryTrendChart' })
    expect(trends.map(item => item.props('metric').label)).toEqual(['Completed tasks', 'Completed tickets', 'First-review acceptance', 'Changes requested', 'Stops', 'Recorded work time'])
    for (const item of trends) {
      expect(item.props('totals')).toEqual(fixture.delivery_trends.totals)
      expect(item.props('days')).toEqual(fixture.delivery_trends.daily)
    }
    expect(wrapper.getComponent({ name: 'AgentActivityChart' }).props('days')).toEqual(fixture.daily)
    expect(wrapper.text()).not.toMatch(/Top tasks|stop reason|Where input goes/)
    expect(wrapper.text()).not.toContain('Token details')
    expect(wrapper.find('details').exists()).toBe(false)
    wrapper.unmount()
  })
  it.each(['agent', 'model', 'agent_model'] as const)('shows exact distinct %s identities and totals without a second calculation owner', group => {
    const fixture = groupedAgentStatsFixture(group)
    const wrapper = render(fixture)
    const rows = wrapper.findAll('.agent-activity__row')
    expect(rows).toHaveLength(fixture.rows.length)
    expect(rows.map(row => row.get('.agent-activity__row-value').text())).toEqual(fixture.rows.map(row => row.reported_usage.total!).sort((a, b) => b - a).map(String))
    expect(new Set(rows.map(row => row.get('.agent-activity__swatch').attributes('style'))).size).toBe(rows.length)
    if (group !== 'agent') expect(wrapper.text()).toContain('gpt-6.1-sol')
    wrapper.unmount()
  })
  it('emits one date/group filter and retains the selected token metric through reload', async () => {
    const wrapper = render(undefined, { filters: { ...localActivityFilters(), start_date: '2026-11-02', end_date: '2026-11-30' } })
    expect(wrapper.find('input[type="date"]').exists()).toBe(false)
    const [from, through] = wrapper.findAll('.agent-activity__dates input')
    await from.setValue('11/31/2026')
    expect(wrapper.emitted('filters')).toBeUndefined()
    await from.setValue('11/01/2026')
    await from.trigger('blur')
    await through.trigger('keydown', { key: 'ArrowDown' })
    const day = document.querySelector<HTMLButtonElement>('[aria-label="Sunday, November 29, 2026"]')!
    day.click()
    day.click()
    await wrapper.findAll('button').find(item => item.text() === 'Agent + model')!.trigger('click')
    expect(wrapper.emitted('filters')).toEqual([[{ start_date: '2026-11-01' }], [{ end_date: '2026-11-29' }], [{ group_by: 'agent_model' }]])
    wrapper.getComponent({ name: 'AgentActivityChart' }).vm.$emit('update:field', 'cache_read')
    await wrapper.setProps({ summary: null, loading: true })
    await wrapper.setProps({ summary: agentStatsFixture(), loading: false })
    expect(wrapper.getComponent({ name: 'AgentActivityChart' }).props('field')).toBe('cache_read')
    wrapper.unmount()
  })
  it('labels retained content from the loaded grouping and marks pending regrouping', async () => {
    const wrapper = render()
    await wrapper.setProps({ filters: { ...localActivityFilters(), group_by: 'agent' as ActivityGroup }, loading: true })
    expect(wrapper.get('[aria-label="Usage by model"]').text()).toContain('recorded-sol')
    expect(wrapper.text()).toContain('Updating grouping')
    expect(wrapper.text()).not.toContain('Refreshing')
    wrapper.unmount()
  })
  it('does not manufacture a start day from a cleared Through field or a year before 0001', async () => {
    const filters = { ...localActivityFilters(), start_date: '0001-01-01', end_date: '' }
    const wrapper = render(undefined, { filters })
    const period = wrapper.getComponent({ name: 'UiSelect' })
    expect(period.props('disabled')).toBe(true)
    await wrapper.setProps({ filters: { ...filters, end_date: '0001-01-03' } })
    expect(period.props('options')[0]).toMatchObject({ value: '7', disabled: true })
    await wrapper.setProps({ filters: { ...filters, end_date: '0001-01-07' } })
    expect(period.props('options')[0]).toMatchObject({ value: '7', disabled: false })
    period.vm.$emit('update:modelValue', '7')
    expect(wrapper.emitted('filters')).toEqual([[{ start_date: '0001-01-01' }]])
    wrapper.unmount()
  })
  it('replaces unfinished edits on explicit reselection of the same period only', async () => {
    const filters = { ...localActivityFilters(), start_date: '2026-10-08', end_date: '2026-10-14' }
    const wrapper = render(undefined, { filters })
    const from = () => wrapper.get<HTMLInputElement>('.agent-activity__dates input')
    await from().setValue('13/32/2026')
    await wrapper.setProps({ filters: { ...filters }, loading: true })
    expect(from().element.value).toBe('13/32/2026')
    await wrapper.get('.agent-activity__dates [role="combobox"]').trigger('click')
    const option = new DOMWrapper(document.body).findAll('[role="option"]').find(item => item.text() === 'Last 7 days')!
    await option.trigger('click')
    await flushPromises()
    expect(from().element.value).toBe('10/08/2026')
    expect(from().element.validity.valid).toBe(true)
    expect(wrapper.find('.agent-activity__dates [role="alert"]').exists()).toBe(false)
    expect(wrapper.emitted('filters')).toEqual([[{ start_date: '2026-10-08' }]])
    wrapper.unmount()
  })
  it('retains all six slots in empty/partial states and keeps stale errors and undated exclusions explicit', async () => {
    const wrapper = render(undefined, { summary: null, loading: true })
    expect(wrapper.find('[aria-label="Loading Agent activity"]').exists()).toBe(true)
    expect(wrapper.findAll('.agent-activity__trends .ui-skeleton').length).toBeGreaterThanOrEqual(6)
    expect(wrapper.get('[role="status"]').text()).toContain('Loading usage')
    expect(wrapper.text()).not.toContain('No recorded')
    await wrapper.setProps({ loading: false, error: 'Request failed' })
    expect(wrapper.text()).toContain('Request failed')
    const fixture = agentStatsFixture()
    fixture.undated.launch_attempts = 1
    await wrapper.setProps({ summary: fixture })
    expect(wrapper.text()).toContain('Previously loaded Agent activity')
    expect(wrapper.text()).toContain('1 attempt has no recorded start date')
    await wrapper.setProps({ summary: agentStatsFixture({ rows: [], daily: [], totals: fixture.undated }), error: null })
    expect(wrapper.text()).toContain('No recorded usage in this date range')
    expect(wrapper.findAllComponents({ name: 'DeliveryTrendChart' })).toHaveLength(6)
    expect(wrapper.findComponent({ name: 'AgentActivityChart' }).exists()).toBe(true)
    wrapper.unmount()
  })
})
