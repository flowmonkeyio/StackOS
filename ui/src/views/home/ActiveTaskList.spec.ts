import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { TrackerItemStatus } from '@/api'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { openTrackerStatusStream } from '@/lib/task-tracker/liveEvents'
import ActiveTaskList from './ActiveTaskList.vue'
import { emptyFilters } from './activeTaskFilters'
import { activeTaskFixture, activeTasksFixture } from './activeTaskFixtures'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/task-tracker/liveEvents', async original => ({ ...await original<object>(), openTrackerStatusStream: vi.fn(() => ({ close: vi.fn() })) }))
afterEach(() => { vi.mocked(callOperation).mockReset() })
function baseline() {
  const stream = vi.mocked(openTrackerStatusStream).mock.lastCall![0]
  stream.onFrame?.(Date.now())
  stream.onUsage?.({ tasks: [], tickets: [], replace: true })
}

describe('active-list read states', () => {
  it('clears a refused graph return and retries with every status visible', async () => {
    const history = createMemoryHistory()
    const router = createRouter({ history, routes: [{ path: '/', component: ActiveTaskList }] })
    await router.push('/')
    history.replace('/', { ...history.state, homeTasks: {
      path: '/', projectId: null, query: 'Private task', filters: emptyFilters('failed'),
    } })
    vi.mocked(callOperation).mockRejectedValue(new ApiError('Access refused', 403, {}))
    const wrapper = mount(ActiveTaskList, { global: { plugins: [router, createPinia()] } })
    try {
      expect(wrapper.get('.work-choice.failed').attributes('aria-pressed')).toBe('true')
      baseline()
      await flushPromises()
      expect(history.state.homeTasks).toBeNull()
      expect(wrapper.get<HTMLInputElement>('input[type="search"]').element.value).toBe('')
      expect(wrapper.get('.work-choice.all').attributes('aria-pressed')).toBe('true')
      vi.mocked(callOperation).mockResolvedValue(activeTasksFixture(null, [
        activeTaskFixture({ delivery: null }),
        activeTaskFixture({ id: 2, key: 'retry', status: TrackerItemStatus.failed, delivery: null }),
      ]))
      await wrapper.get('[role="alert"] button').trigger('click')
      await flushPromises()
      expect(wrapper.findAll('.active-task-row')).toHaveLength(2)
    } finally { wrapper.unmount() }
  })

  it('distinguishes loading, failed reads and measured empty membership', async () => {
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementation(() => new Promise(resolve => { finish = resolve }) as never)
    const wrapper = mount(ActiveTaskList, { global: { plugins: [createPinia()] } })
    try {
      expect(wrapper.find('[aria-label="Loading active tasks"]').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('0 tasks')
      baseline()
      await flushPromises()
      expect(wrapper.find('[aria-label="Loading active tasks"]').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('0 tasks')
      expect(wrapper.text()).not.toContain('No tasks are in progress')
      finish(activeTasksFixture(null, []))
      await flushPromises()
      expect(wrapper.text()).toContain('No tasks are in progress.')
      expect(wrapper.text()).toContain('0 tasks')
      expect(wrapper.get('.work-choice.failed').text()).toBe('Failed 0')
      let finishRefresh!: (value: unknown) => void
      vi.mocked(callOperation).mockImplementation(() => new Promise(resolve => { finishRefresh = resolve }) as never)
      const read = (wrapper.vm as unknown as { refresh: () => Promise<void> }).refresh()
      await flushPromises()
      expect(wrapper.find('[aria-label="Loading active tasks"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('No tasks are in progress.')
      finishRefresh(activeTasksFixture(null, []))
      await read
    } finally { wrapper.unmount() }
    vi.mocked(callOperation).mockRejectedValue(new Error('Fixture service unavailable'))
    const failed = mount(ActiveTaskList, { global: { plugins: [createPinia()] } })
    try {
      baseline()
      await flushPromises()
      expect(failed.text()).toContain('Fixture service unavailable')
      expect(failed.text()).not.toContain('No tasks are in progress')
      expect(failed.text()).not.toContain('0 tasks')
      expect(failed.get('.work-choice.all').attributes('aria-pressed')).toBe('true')
    } finally { failed.unmount() }
  })
})
