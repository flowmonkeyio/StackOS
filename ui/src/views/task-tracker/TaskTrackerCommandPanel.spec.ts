import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import TaskTrackerCommandPanel from './TaskTrackerCommandPanel.vue'

describe('Graph task progress', () => {
  it('shows the whole-task fraction and real proportion, and retires them with the task', async () => {
    const wrapper = mount(TaskTrackerCommandPanel, { props: {
      viewMode: 'graph',
      activeTaskKey: 'migration',
      taskOptions: [{ value: 'migration', label: '#43 Rehearse the migration', rightLabel: 'In Progress', rightMeta: '7/15', rightTone: 'info' }],
      taskId: 43, taskStatus: 'in-progress', completedCount: 7, totalCount: 15,
      boardFilters: { clauses: [], completed: 'all', hideEmptyColumns: false },
      workflowOptions: [], assigneeOptions: [], taskRowsCount: 1, tasksCount: 1, indexAvailable: true, taskAvailable: true,
    } })
    expect(wrapper.get('[aria-label="Selected task"] strong').text()).toBe('Rehearse the migration')
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuetext')).toBe('7 of 15')
    expect(parseFloat(wrapper.get<HTMLElement>('.ticket-progress__fill').element.style.width)).toBeCloseTo(7 / 15 * 100)
    expect(wrapper.get('.tracker-command-panel__progress').text()).toContain('7/15 complete')
    await wrapper.setProps({ completedCount: 0, totalCount: 15 })
    expect(wrapper.get<HTMLElement>('.ticket-progress__fill').element.style.width).toBe('0%')
    await wrapper.setProps({ totalCount: 0 })
    expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('0/0 complete')
    await wrapper.setProps({ totalCount: undefined })
    expect(wrapper.find('.ticket-progress').exists()).toBe(false)
    await wrapper.setProps({ taskAvailable: false, completedCount: 7, totalCount: 15 })
    expect(wrapper.find('.tracker-command-panel__progress').exists()).toBe(false)
    expect(wrapper.get('.task-buttons button').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })
})
