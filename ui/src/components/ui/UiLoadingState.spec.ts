import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import UiLoadingState from './UiLoadingState.vue'
import UiMetricCard from './UiMetricCard.vue'
import UiProgressBar from './UiProgressBar.vue'

describe('Shared loading presentation', () => {
  it('names each loading region, keeps skeletons silent and switches to inline refresh', async () => {
    const wrapper = mount(UiLoadingState, { props: { label: 'Loading projects', shape: 'summary' } })
    expect(wrapper.get('[role="status"]').attributes('aria-label')).toBe('Loading projects')
    expect(wrapper.findAll('[data-shape="block"][aria-hidden="true"]')).toHaveLength(3)
    await wrapper.setProps({ shape: 'detail' })
    expect(wrapper.find('.ui-skeleton').exists()).toBe(true)
    expect(wrapper.find('[data-shape="block"]').exists()).toBe(false)
    await wrapper.setProps({ inline: true, label: 'Refreshing projects' })
    expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
    expect(wrapper.get('[role="status"]').text()).toBe('Refreshing projects')
  })

  it('keeps stale values and deltas out of a cold metric until an actual zero is ready', async () => {
    const metric = mount(UiMetricCard, {
      props: { label: 'Cost', value: 145, delta: 12, loading: true },
      slots: { spark: '<span>History</span>' },
    })
    expect(metric.get('[role="status"]').attributes('aria-label')).toBe('Loading Cost')
    expect(metric.text()).toBe('Cost')
    await metric.setProps({ value: 0, delta: 0, loading: false })
    expect(metric.find('[role="status"]').exists()).toBe(false)
    expect(metric.text()).toContain('0')
    expect(metric.text()).toContain('History')
  })

  it('only reports measured progress to the visible formatter and accessibility tree', async () => {
    const format = vi.fn((value: number) => `${value} done`)
    const bar = mount(UiProgressBar, { props: { format, showLabel: true, ariaLabel: 'Transfer' } })
    expect(bar.get('[role="progressbar"]').attributes('aria-label')).toBe('Transfer')
    expect(bar.get('[role="progressbar"]').attributes('aria-valuenow')).toBeUndefined()
    expect(format).not.toHaveBeenCalled()
    await bar.setProps({ value: 0 })
    expect(bar.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('0')
    expect(bar.text()).toBe('0 done')
  })
})
