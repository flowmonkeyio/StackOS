import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { TaskDeliveryStateOutStatus, WorkDurationOutCoverage } from '@/api'
import { createMemoryHistory, createRouter } from 'vue-router'
import { usageFeedKey } from '@/composables/useUsageFeed'
import type { UsageFeedState } from '@/lib/usageUpdates'
import { activeTaskFixture } from './activeTaskFixtures'
import ActiveTaskRow from './ActiveTaskRow.vue'

afterEach(() => { document.body.innerHTML = ''; vi.useRealTimers() })

describe('continuous Home task rows', () => {
  it('puts priority after the full title and keeps project, task number and automation in reading order', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
    await router.push('/')
    const task = activeTaskFixture({
      id: 1234, title: 'Review project milestones • align reporting periods and update the dashboard',
      key: 'plan / Q3', delivery: null, priority_key: 'p1',
    })
    task.project.name = 'Atlas'
    const wrapper = mount(ActiveTaskRow, { props: { task, global: true }, global: { plugins: [router] } })
    try {
      const identity = wrapper.get('.active-task-row__identity')
      const labels = () => identity.findAll('.active-task-row__title, .ui-badge, .active-task-row__project, .active-task-row__id, .active-task-row__automated')
        .map(label => label.text())
      expect(labels()).toEqual([task.title, 'P1', 'Atlas', '#1234'])
      expect(identity.get('[aria-label="Priority P1"]').text()).toBe('P1')
      expect(identity.get('a').attributes('href')).toBe('/projects/1/tasks?view=graph&task=plan%20%2F%20Q3')

      const title = 'UnbrokenTitle'.repeat(12)
      const project = { ...task.project, name: 'RenamedProject'.repeat(12) }
      const reason = 'Required verification blocked by ' + 'producer'.repeat(15)
      const delivery = { status: TaskDeliveryStateOutStatus.stopped, ticketKey: 'child', reason, stop_context: null }
      await wrapper.setProps({ task: { ...task, title, project, delivery } })
      expect(labels()).toEqual([title, 'P1', project.name, '#1234', 'Automated'])
      expect(identity.get('.active-task-row__goal.text-warning-fg').text()).toBe(reason)
      expect(identity.get('.active-task-row__project').attributes('title')).toBe(project.name)
      await wrapper.setProps({ global: false })
      expect(labels()).toEqual([title, 'P1', '#1234', 'Automated'])
      expect(identity.text()).not.toContain(project.name)
      expect(wrapper.get('.ticket-progress__count').text()).toBe('2/7')
    } finally { wrapper.unmount() }
  })

  it('shows a single proportional fill for completed tickets, including small fractions and updates', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
    await router.push('/')
    const task = activeTaskFixture()
    const wrapper = mount(ActiveTaskRow, { props: { task }, global: { plugins: [router] } })
    try {
      const summary = task.ticket_summary!
      for (const [done, total] of [[17, 23], [23, 27], [30, 44], [9, 13], [15, 19], [0, 12], [1, 10000], [50, 50]] as const) {
        await wrapper.setProps({ task: { ...task, ticket_summary: {
          ...summary, total_count: total, terminal_count: total, status_counts: { complete: done, skipped: total - done },
        } } })
        const cell = wrapper.get('.ticket-data')
        expect(cell.text()).toBe(`${done}/${total}`)
        expect(cell.get('.ticket-progress__count').attributes('aria-hidden')).toBe('true')
        expect(cell.findAll('[role="progressbar"]')).toHaveLength(1)
        const bar = cell.get('[role="progressbar"]')
        expect(bar.attributes('aria-label')).toBe('Tickets complete')
        expect(bar.attributes('aria-valuenow')).toBe(String(done))
        expect(bar.attributes('aria-valuemax')).toBe(String(total))
        expect(bar.attributes('aria-valuetext')).toBe(`${done} of ${total}`)
        expect(bar.element.childElementCount).toBe(1)
        // CSSOM serializes percentages to six significant digits.
        expect(parseFloat(bar.get<HTMLElement>('.ticket-progress__fill').element.style.width)).toBeCloseTo(done / total * 100, 4)
      }
      await wrapper.setProps({ task: { ...task, ticket_summary: { ...summary, total_count: 0, terminal_count: 0, status_counts: {} } } })
      expect(wrapper.get('.ticket-progress__count').text()).toBe('0/0')
      expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
      await wrapper.setProps({ task: { ...task, ticket_summary: null } })
      expect(wrapper.get('.ticket-data').text()).toBe('N/A tickets unavailable')
      expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('keeps canonical Work time and coverage through live, stopped and final observations (global=%s)', async global => {
    // Start the frame clock at the fixture time. Moving it backwards after
    // creation can put Vitest's first animation frame beyond the 20ms window.
    vi.useFakeTimers({ now: new Date('2026-11-11T19:22:00Z') })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
    await router.push('/')
    const execution = { invocation_id: 'owned', ticket_key: 'child', agent: 'sdlc_delivery', host_key: 'codex', model: 'exact-model', started_at: '2026-11-11T19:00:00Z', live_usage: null }
    const work_duration = { coverage: WorkDurationOutCoverage.partial, total_seconds: 840, observed_at: '2026-11-11T19:21:00Z', endpoint_at: '2026-11-11T19:21:00Z', recorded_intervals: 2, unavailable_intervals: 1, live: [execution] }
    const task = activeTaskFixture({ active_execution: execution, work_duration })
    const feed = ref<UsageFeedState>({ status: 'live', receivedAt: Date.now() })
    const wrapper = mount(ActiveTaskRow, { props: { task, global }, global: { plugins: [router], provide: { [usageFeedKey as symbol]: feed } } })
    try {
      expect(wrapper.get('[aria-label="Work time: 15m"]').text()).toBe('15m')
      // The shared usage canvas owner batches its initial paint in one frame.
      await vi.advanceTimersByTimeAsync(20)
      expect(vi.getTimerCount()).toBe(0)
      feed.value = { status: 'reconnecting', receivedAt: Date.now() }
      await wrapper.vm.$nextTick()
      expect(wrapper.get('.active-execution-line__elapsed').text()).toBe('14m')
      await wrapper.setProps({ task: { ...task, active_execution: null, work_duration: { ...work_duration, total_seconds: 960, coverage: WorkDurationOutCoverage.complete, live: [] } } })
      vi.setSystemTime(new Date('2026-11-12T19:22:00Z'))
      feed.value = { status: 'live', receivedAt: Date.now() }
      await wrapper.vm.$nextTick()
      expect(wrapper.get('[aria-label="Work time: 16m"]').text()).toBe('16m')
      await wrapper.setProps({ task: { ...task, active_execution: null, work_duration: { ...work_duration, total_seconds: 0, coverage: WorkDurationOutCoverage.complete, live: [] } } })
      expect(wrapper.get('[aria-label="Work time: 0m"]').text()).toBe('0m')
      await wrapper.setProps({ task: { ...task, active_execution: null, work_duration: null } })
      expect(wrapper.get('[aria-label="Work time: N/A · Unavailable"]').text()).toBe('N/A')
      const navigated = new Promise<void>(resolve => router.afterEach(() => resolve()))
      await wrapper.get('a').trigger('click')
      await navigated
      expect(router.currentRoute.value.fullPath).toBe('/projects/1/tasks?view=graph&task=active-work')
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('keeps text hints and focused execution details without a full-row hover or focus tooltip', async () => {
    vi.useFakeTimers()
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
    await router.push('/')
    const model = 'exact-recorded-model-with-a-very-long-identity-and-effort-suffix'
    const agent = 'sdlc_delivery_reviewer_with_a_very_long_role'
    const owner = 'Manual owner with a very long assignment identity'
    const task = activeTaskFixture({ active_execution: { invocation_id: 'fixture', ticket_key: 'child', agent, host_key: 'codex', model, started_at: '2026-11-11T19:00:00Z', live_usage: null } })
    const wrapper = mount(ActiveTaskRow, { attachTo: document.body, props: { task, global: true }, global: { plugins: [router] } })
    try {
      const focus = async (selector: string) => {
        wrapper.get<HTMLElement>(selector).element.focus()
        await vi.advanceTimersByTimeAsync(350)
      }
      const link = wrapper.get('a')
      expect(link.attributes('title')).toBeUndefined()
      expect(link.attributes('aria-label')).toBeUndefined()
      expect(link.text()).toContain('Open task graph')
      expect(link.text()).toContain(task.title)
      expect(link.text()).toContain(task.goal)
      expect(wrapper.get('.active-task-row__project').attributes('title')).toBe(task.project.name)
      expect(wrapper.get('.active-task-row__title').attributes('title')).toBe(task.title)
      expect(wrapper.get('.active-task-row__goal').attributes('title')).toBe(task.goal)
      await link.trigger('mouseenter')
      await vi.advanceTimersByTimeAsync(350)
      expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
      await link.trigger('mouseleave')
      await focus('a')
      expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
      await focus('.active-execution-line')
      expect(wrapper.findAll('[role="tooltip"]')).toHaveLength(1)
      expect(wrapper.get('[role="tooltip"]').text()).toContain(model)
      expect(wrapper.get('[role="tooltip"]').text()).toContain(agent)
      expect(wrapper.get('[role="tooltip"]').text()).not.toContain(task.title)
      expect(router.currentRoute.value.fullPath).toBe('/')
      await wrapper.setProps({ task: activeTaskFixture({ delivery: null, agent_stats: null, owner }) })
      expect(wrapper.get('[role="tooltip"]').text()).toBe(`Assigned: ${owner}`)
      await focus('a')
      expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('uses canonical status, current and Last identities, measured zero and unknown values', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
    await router.push('/')
    const feed = ref<UsageFeedState>({ status: 'live', receivedAt: Date.now() })
    const task = activeTaskFixture({ delivery: { status: TaskDeliveryStateOutStatus.running, ticketKey: 'child', reason: null, stop_context: null },
      active_execution: { invocation_id: 'actual-fixture', ticket_key: 'child', agent: 'sdlc_delivery', host_key: 'codex', model: 'exact-recorded-model', started_at: '2026-11-11T19:00:00Z', live_usage: null } })
    const wrapper = mount(ActiveTaskRow, { props: { task, global: true }, global: { plugins: [router], provide: { [usageFeedKey as symbol]: computed(() => feed.value) } } })
    try {
      const slots = ['.active-task-row__goal', '.active-task-row__execution', '.task-state', '.task-time', '[data-usage-field="cache_read"] dd']
      const elements = slots.map(selector => wrapper.get(selector).element)
      expect(wrapper.classes()).toContain('active-task-row--automated')
      expect(wrapper.text()).toContain('Starting')
      expect(wrapper.text()).toContain('Live')
      expect(wrapper.text()).toContain('2/7')
      expect(wrapper.text()).toContain('exact-recorded-model')
      expect(wrapper.get('a').text()).toContain('Recorded task goal')
      feed.value = { status: 'reconnecting', receivedAt: Date.now() }
      await wrapper.vm.$nextTick()
      expect(wrapper.find('.usage-live-indicator--live').exists()).toBe(false)
      expect(wrapper.text()).toContain('Reconnecting')
      task.agent_stats!.last_execution = { agent: 'sdlc_review', host_key: 'codex', model: 'last-exact', started_at: '2026-11-11T18:00:00Z', invocation_id: null, ticket_key: 'child' }
      await wrapper.setProps({ task: { ...task, active_execution: null, delivery: { status: TaskDeliveryStateOutStatus.stopped, ticketKey: 'child', reason: 'Required verification blocked', stop_context: null } } })
      expect(wrapper.text()).toContain('Last: Review')
      expect(wrapper.text()).toContain('Required verification blocked')
      expect(wrapper.findAll('.ui-badge').filter(badge => badge.text() === 'Stopped')).toHaveLength(1)
      expect(wrapper.find('.usage-live-indicator').exists()).toBe(false)
      expect(wrapper.get('.active-task-row__goal').attributes('title')).toBe('Required verification blocked')
      const waiting = activeTaskFixture()
      waiting.agent_stats!.reported_usage.cache_read = 987_654_321
      await wrapper.setProps({ task: waiting })
      expect(wrapper.get('.active-task-row__execution').text()).toContain('Assigned: Operator')
      expect(wrapper.get('[data-usage-field="cache_read"] dd > span').text()).toBe('987.65M')
      expect(wrapper.find('.active-task-row__goal.text-warning-fg').exists()).toBe(false)
      slots.forEach((selector, index) => expect(wrapper.get(selector).element).toBe(elements[index]))
      await wrapper.setProps({ task: activeTaskFixture({ agent_stats: null }) })
      expect(wrapper.findAll('dd').map(value => value.text())).toEqual(['N/A', 'N/A', 'N/A'])
      const zero = activeTaskFixture()
      zero.agent_stats!.reported_usage = { ...zero.agent_stats!.reported_usage, input: 0, remaining_input: 0, cache_read: 0, output: 0 }
      await wrapper.setProps({ task: zero })
      expect(wrapper.findAll('dd').map(value => value.text())).toEqual(['0', '0', '0'])
      await wrapper.setProps({ task: activeTaskFixture({ delivery: null, agent_stats: null, owner: 'Manual owner' }) })
      expect(wrapper.classes()).not.toContain('active-task-row--automated')
      expect(wrapper.text()).not.toContain('Automated')
      expect(wrapper.find('.agent-usage-summary').exists()).toBe(false)
      expect(wrapper.text()).toContain('Assigned: Manual owner')
      expect(wrapper.text()).not.toContain('active-work')
      await wrapper.setProps({ task: activeTaskFixture({ delivery: null, agent_stats: null, owner: null }) })
      expect(wrapper.get('.active-task-row__execution').text()).toBe('Unassigned')
    } finally { wrapper.unmount() }
  })
})
