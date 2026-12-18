import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import { DeliveryMetricCoverageOutStatus, TaskDeliveryStateOutStatus, TaskDeliveryStopContextOutCode } from '@/api'
import HomeView from './HomeView.vue'
import App from '@/App.vue'
import { activeTaskFixture, activeTasksFixture, stoppedDeliveryFixture } from './home/activeTaskFixtures'
import { agentStatsFixture } from './home/agentStatsFixtures'
import { localActivityFilters } from '@/lib/agentActivity'

const ORIG_FETCH = globalThis.fetch
enableAutoUnmount(afterEach)

describe('HomeView', () => {
  it('updates the mounted dashboard silently on live events and joins manual refresh to the pending reads', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    let hold = false
    const pending: (() => void)[] = []
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      if (url.includes('/context/timeline/stream')) {
        return new Response(new ReadableStream<Uint8Array>({ start(controller) { stream = controller } }),
          { headers: { 'Content-Type': 'text/event-stream' } })
      }
      if (hold && /tracker\.(agentStatsAll|activeTasksAll)/.test(url)) {
        await new Promise<void>(done => pending.push(done))
        if (url.includes('activeTasksAll')) return json(activeTasksFixture(null, [activeTaskFixture({ title: 'Updated delivery' })]))
      }
      return defaultFetch(url, init)
    }) as typeof fetch
    const wrapper = await mountHome()
    const send = (event: string, data: unknown) =>
      stream.enqueue(new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`))
    const update = { projection: 'ui', scope_complete: true, project_id: null, scope: 'global', replace: true, tasks: [], tickets: [] }
    try {
      send('tracker-usage', { updates: update })
      await flushPromises()
      const row = wrapper.get('.active-task-row').element
      const chart = wrapper.get('.agent-activity__analysis').element
      const connections = wrapper.get('[aria-label="Connected tools"]').element
      const usageRows = () => [...wrapper.get('.agent-activity').element.children].map(child => child.className)
      const settled = usageRows()
      const refresh = wrapper.get('.ui-page-header [aria-label="Refresh"]')
      hold = true
      send('heartbeat', { cursor: 1 })
      await flushPromises()
      expect(pending).toHaveLength(0)
      send('tracker-usage', { updates: { ...update, covered_event_id: 2 } })
      send('tracker-status', { id: 2, project_id: 1, event_type: 'tracker.execution.changed' })
      await flushPromises()
      expect(pending).toHaveLength(2)
      expect(wrapper.text()).not.toMatch(/Refreshing…|Updating usage…|Loading active tasks|Updates reconnecting/)
      expect(wrapper.find('[aria-busy="true"]').exists()).toBe(false)
      expect(wrapper.get('.active-task-row').element).toBe(row)
      expect(usageRows()).toEqual(settled)
      await refresh.trigger('click')
      await flushPromises()
      expect(refresh.attributes('aria-busy')).toBe('true')
      expect(wrapper.get('.agent-activity__heading [role="status"]').text()).toContain('Updating usage')
      expect(usageRows()).toEqual(settled)
      expect(wrapper.get('.agent-activity__analysis').element).toBe(chart)
      expect(wrapper.get('[aria-label="Connected tools"]').element).toBe(connections)
      expect(pending).toHaveLength(2)
      pending.splice(0).forEach(done => done())
      await flushPromises()
      expect(refresh.attributes('aria-busy')).toBeUndefined()
      expect(usageRows()).toEqual(settled)
      expect(wrapper.find('.agent-activity__heading [role="status"]').exists()).toBe(false)
      expect(wrapper.get('.active-task-row').text()).toContain('Updated delivery')
      expect(wrapper.get('.active-task-row').element).toBe(row)
    } finally {
      wrapper.unmount()
      stream.close()
      pending.forEach(done => done())
    }
  })

  it('retires the tool inspector and in-flight readings when host access is withdrawn', async () => {
    let denied = false
    let finish!: (result: Response) => void
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      if (denied && url.includes('hostMcp.status')) return json({ detail: 'Host access lost' }, 403)
      if (denied && url.includes('hostMcp.subscriptions')) return new Promise(resolve => { finish = resolve })
      return defaultFetch(url, init)
    }) as typeof fetch
    const wrapper = await mountHome()
    const tools = wrapper.get('[aria-label="AI tool connections"]')
    await tools.get('[aria-label="Manage Codex"]').trigger('click')
    expect(tools.get('[role="dialog"]').text()).toContain('ChatGPT Pro')
    denied = true
    await tools.get('[aria-label="Refresh AI tools"]').trigger('click')
    await flushPromises()
    expect(tools.find('[role="dialog"]').exists()).toBe(false)
    expect(tools.text()).not.toContain('ChatGPT Pro')
    expect(tools.text()).toContain('Host access lost')
    finish(await defaultFetch('/api/v1/operations/hostMcp.subscriptions/call'))
    await flushPromises()
    expect(tools.text()).not.toContain('ChatGPT Pro')
    denied = false
    await tools.findAll('button').find(item => item.text() === 'Retry')!.trigger('click')
    await flushPromises()
    expect(tools.text()).toContain('ChatGPT Pro')
    expect(tools.find('[role="dialog"]').exists()).toBe(false)
  })
  it('commits global reporting dates and visibility in one read without disturbing current tasks', async () => {
    globalThis.fetch = vi.fn(async (input, init) => defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    const task = wrapper.get('.active-task-row').element
    vi.mocked(fetch).mockClear()
    await wrapper.get('.date-button').trigger('click')
    const dialog = wrapper.get('[role="dialog"]')
    await dialog.findAll('button').find(item => item.text() === 'Archived')!.trigger('click')
    const [from, through] = dialog.findAll('input[placeholder="MM/DD/YYYY"]')
    await from!.setValue('07/09/2026')
    await through!.setValue('07/01/2026')
    expect(dialog.get('[role="alert"]').text()).toContain('ordered date range')
    expect(dialog.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    expect(fetch).not.toHaveBeenCalled()
    await through!.setValue('07/22/2026')
    ;(dialog.get('button[type="submit"]').element as HTMLButtonElement).click()
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(fetch).toHaveBeenCalledOnce()
    const [url, init] = vi.mocked(fetch).mock.calls[0]!
    expect(url).toContain('tracker.agentStatsAll')
    expect(JSON.parse(String(init?.body)).arguments).toMatchObject({ is_active: false, start_date: '2026-07-09', end_date: '2026-07-22' })
    expect(wrapper.get('.date-button').text()).toContain('Archived projects')
    expect(wrapper.get('.date-button').text()).toContain('Jul 9')
    expect(wrapper.get('.active-task-row').element).toBe(task)
  })
  it('keeps interrupted work visible alongside current tasks and filters only the accepted rows', async () => {
    const rows = [
      activeTaskFixture({ id: 11, key: 'running', title: 'Current', delivery: null, priority_key: 'p2' }),
      activeTaskFixture({ id: 12, key: 'queued', title: 'Queued', priority_key: 'p1' }),
      activeTaskFixture({ id: 13, key: 'paused', title: 'Paused', priority_key: 'p3', delivery: {
        status: TaskDeliveryStateOutStatus.stopped, reason: 'Earlier check failed', stop_context: null, ticketKey: 'child',
      } }),
      activeTaskFixture({ id: 14, key: 'hold', title: 'Waiting on approval',
        delivery: stoppedDeliveryFixture(TaskDeliveryStopContextOutCode.agent_blocked, 'Approval required') }),
      activeTaskFixture({ id: 15, key: 'test', title: 'Run checks',
        delivery: stoppedDeliveryFixture(TaskDeliveryStopContextOutCode.agent_failed, 'Check returned an error') }),
    ]
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('tracker.activeTasksAll')
      ? json(activeTasksFixture(null, rows)) : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    vi.mocked(fetch).mockClear()
    const section = wrapper.get('.active-task-list')
    const summary = wrapper.get('[aria-label="Current work"]')
    expect(summary.text()).toContain('1 project')
    expect(summary.get('[aria-pressed=true]').text()).toBe('All 5')
    const click = (text: string) => wrapper.findAll('button').find(item => item.text() === text)!.trigger('click')
    const badges = () => section.findAll('.task-state').map(badge => badge.text())
    expect(badges()).toEqual(['In Progress', 'Queued', 'Stopped', 'Blocked', 'Failed'])
    await click('1 in progress')
    expect(section.get('.active-task-row__title').text()).toBe('Current')
    await click('Waiting 1')
    expect(summary.get('[aria-pressed=true]').text()).toBe('Waiting 1')
    expect(section.get('.active-task-row__title').text()).toBe('Queued')
    await click('Stopped 2')
    expect(badges()).toEqual(['Stopped', 'Blocked'])
    const search = section.get('input[type="search"]')
    await search.setValue('blocked')
    expect(badges()).toEqual(['Blocked'])
    expect(section.text()).toContain('Approval required')
    await search.setValue('')
    await click('Failed 1')
    expect(section.get('h2').text()).toBe('Failed tasks')
    expect(badges()).toEqual(['Failed'])
    expect(section.text()).toContain('Check returned an error')
    await click('All 5')
    await click('Filter')
    await click('P2')
    await click('Show 1 task')
    expect(section.findAll('.active-task-row')).toHaveLength(1)
    await section.get('input[type="search"]').setValue('missing')
    expect(section.text()).toContain('No matching tasks.')
    await click('Clear filters')
    expect(section.findAll('.active-task-row')).toHaveLength(5)
    expect(fetch).not.toHaveBeenCalled()
  })
  it('drills into actual daily stops and completions, preserving unavailable versus zero', async () => {
    const delivery = agentStatsFixture().delivery_trends
    delivery.daily = ['2026-01-01', '2026-01-02'].map(date => ({ date, ...structuredClone(delivery.totals) }))
    delivery.daily[0]!.stops.coverage.status = DeliveryMetricCoverageOutStatus.unavailable
    delivery.daily[1]!.completed_tasks.total = delivery.totals.completed_tasks.total = 4
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('tracker.agentStatsAll')
      ? json(agentStatsFixture({ project_id: null, ...JSON.parse(String(init?.body)).arguments, delivery_trends: delivery }))
      : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    const chart = wrapper.get('[aria-label="Delivery activity"]')
    const bars = chart.findAll('.bar-pair')
    expect(bars[0]!.attributes('aria-label')).toContain('0 completed, N/A stops')
    expect(bars[1]!.attributes('aria-label')).toContain('4 completed, 0 stops')
    await bars[1]!.trigger('click')
    expect(chart.get('tr.chosen').text()).toContain('Jan 2')
    expect(chart.get('tbody').text()).toContain('N/A')
    expect(chart.get('tfoot').text()).toContain('4')
  })
  it('links the current report rate and its ticket denominator to Usage without reading again', async () => {
    const delivery = agentStatsFixture().delivery_trends
    Object.assign(delivery.totals.first_review_acceptance, { accepted: 3, reviewed: 4, rate: 0.75 })
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('tracker.agentStatsAll')
      ? json(agentStatsFixture({ project_id: null, ...JSON.parse(String(init?.body)).arguments, delivery_trends: delivery }))
      : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    const jump = wrapper.get('[aria-label="Current work"] .review-summary')
    expect(jump.text()).toContain('75%')
    expect(jump.text()).toContain('3 of 4 tickets')
    expect(jump.text()).toContain('Active projects · Last 30 days')
    vi.mocked(fetch).mockClear()
    await jump.trigger('click')
    expect(document.activeElement).toBe(wrapper.get('.usage-anchor h2').element)
    expect(fetch).not.toHaveBeenCalled()
  })
  it('retries only the failed Usage read, keeps same-scope data on 503 and clears it on denial', async () => {
    let status = 503
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('tracker.agentStatsAll') && status !== 200
      ? Response.json({ detail: 'Read failed' }, { status }) : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    const usage = wrapper.get('[aria-label="Agent activity"]')
    const retry = () => usage.findAll('button').find(button => button.text() === 'Retry')!
    expect(usage.get('[role="alert"]').text()).toContain('Read failed')
    expect(usage.text()).not.toContain('recorded-sol')
    vi.mocked(fetch).mockClear()
    status = 200
    await retry().trigger('click'); await flushPromises()
    expect(fetch).toHaveBeenCalledOnce()
    expect(String(vi.mocked(fetch).mock.lastCall![0])).toContain('tracker.agentStatsAll')
    expect(usage.text()).toContain('recorded-sol')
    status = 503
    await usage.findAll('button').find(button => button.text() === 'Agent')!.trigger('click')
    await flushPromises()
    expect(usage.text()).toContain('recorded-sol')
    expect(usage.get('[role="alert"]').text()).toContain('Read failed')
    status = 403
    await retry().trigger('click'); await flushPromises()
    expect(usage.text()).not.toContain('recorded-sol')
    expect(usage.get('[role="alert"]').text()).toContain('Read failed')
  })
  it('keeps the page Refresh idle during a grouping read and joins it on explicit Refresh', async () => {
    globalThis.fetch = vi.fn(async (input, init) => defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    try {
      let finish!: (value: Response) => void
      vi.mocked(fetch).mockImplementation(async (input, init) => String(input).includes('tracker.agentStatsAll')
        ? new Promise<Response>(resolve => { finish = resolve }) : defaultFetch(String(input), init))
      const chart = wrapper.findComponent({ name: 'AgentActivityChart' }).element
      await wrapper.findAll('button').find(button => button.text() === 'Agent')!.trigger('click')
      await flushPromises()
      const refresh = wrapper.get('.ui-page-header').findAll('button').find(button => button.text() === 'Refresh')!
      expect(refresh.attributes('aria-busy')).toBeUndefined()
      expect(wrapper.findComponent({ name: 'AgentActivityChart' }).element).toBe(chart)
      const calls = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('tracker.agentStatsAll')).length
      await refresh.trigger('click'); await flushPromises()
      expect(refresh.attributes('aria-busy')).toBe('true')
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('tracker.agentStatsAll'))).toHaveLength(calls)
      finish(json(agentStatsFixture({ project_id: null, is_active: true, ...localActivityFilters(), group_by: 'agent' as never })))
      await flushPromises()
      expect(refresh.attributes('aria-busy')).toBeUndefined()
    } finally { wrapper.unmount() }
  })
  beforeEach(() => {
    setActivePinia(createPinia())
    Reflect.deleteProperty(window, 'stackosDesktop')
    vi.restoreAllMocks()
  })

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    Reflect.deleteProperty(window, 'stackosDesktop')
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('opens all project queues and saves through the real operation client without reloading other widgets', async () => {
    let limits = [3, 3]
    const capacity = () => ({ scope: 'project', supported_min: 1, supported_max: 32,
      projects: limits.map((limit, index) => ({ project_id: index + 1, project_name: `Project ${index + 1}`,
        project_slug: `project-${index + 1}`, configured_limit: limit, running_count: 1, queued_count: 2 })) })
    globalThis.fetch = vi.fn(async (url, init) => {
      if (String(url).includes('tracker.setDeliveryCapacity')) {
        const { arguments: args } = JSON.parse(String(init?.body))
        expect(args.updates).toEqual([{ project_id: 1, max_concurrent_tasks: 6 }, { project_id: 2, max_concurrent_tasks: 5 }])
        limits = [6, 5]
        return json({ data: capacity(), project_id: null, run_id: null })
      }
      return String(url).includes('tracker.deliveryCapacity') ? json(capacity()) : defaultFetch(String(url), init)
    }) as typeof fetch
    const wrapper = await mountHome()
    try {
      expect(vi.mocked(globalThis.fetch).mock.calls.some(([url]) => String(url).includes('tracker.deliveryCapacity'))).toBe(false)
      const before = vi.mocked(globalThis.fetch).mock.calls.length
      await wrapper.get('[data-popover-trigger]').trigger('click'); await flushPromises()
      expect(wrapper.findAll('tbody tr')).toHaveLength(2)
      const inputs = wrapper.findAll('input[type="number"]')
      await inputs[0]!.setValue(6); await inputs[1]!.setValue(5)
      await wrapper.get('form').trigger('submit'); await flushPromises()
      await wrapper.get('[data-popover-trigger]').trigger('click'); await flushPromises()
      expect(wrapper.findAll('input[type="number"]').map(input => (input.element as HTMLInputElement).value)).toEqual(['6', '5'])
      const calls = vi.mocked(globalThis.fetch).mock.calls.slice(before)
      expect(calls.map(([url]) => String(url))).toEqual([
        '/api/v1/operations/tracker.deliveryCapacity/call', '/api/v1/operations/tracker.setDeliveryCapacity/call',
        '/api/v1/operations/tracker.deliveryCapacity/call',
      ])
      const read = JSON.parse(String(calls[0]![1]?.body)).arguments
      expect(read).toEqual({ response_mode: 'raw' })
      expect(wrapper.find('[aria-label="Agent activity"]').exists()).toBe(true)
      expect(wrapper.find('[aria-label="Connected tools"]').exists()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('shows real host reads and disabled native lifecycle controls in a plain browser', async () => {
    globalThis.fetch = vi.fn(async (input, init) => defaultFetch(String(input), init)) as typeof fetch

    const wrapper = await mountHome(true)
    const trigger = wrapper.get('.rail-about button[aria-label="Local service v1.0.3"]')
    expect(trigger.text()).toContain('v1.0.3')
    expect(trigger.attributes('title')).toContain('Running')
    expect(wrapper.find('#cs-main [aria-label="System status"]').exists()).toBe(false)
    expect(wrapper.find('[aria-label="Local backups"]').exists()).toBe(false)
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      '/api/v1/operations/backup.status/call', expect.anything(),
    )
    await trigger.trigger('click')
    await flushPromises()
    const service = new DOMWrapper(document.body).get('[role="dialog"]')
    expect(service.text()).toContain('Running')
    expect(service.findAll('dt').map(label => label.text())).toEqual(['Service', 'Version', 'Uptime', 'Storage', 'Automation'])
    expect(service.findAll('.ui-sidepanel__body button').filter(button => !button.attributes('aria-haspopup')).map((button) => button.text())).toEqual([
      'Refresh',
      'Restart',
      'Run doctor',
      'Install or repair',
    ])
    for (const label of ['Restart', 'Run doctor', 'Install or repair']) {
      expect(
        service
          .findAll('button')
          .find((button) => button.text() === label)
          ?.attributes('disabled'),
      ).toBeDefined()
    }
    expect(
      service
        .findAll('button')
        .find((button) => button.text() === 'Refresh')
        ?.attributes('disabled'),
    ).toBeUndefined()
    expect(service.text()).toContain('Service controls live in the StackOS desktop app.')
    expect(wrapper.text()).toContain('AI tool connections')
    expect(globalThis.fetch).toHaveBeenCalledWith('/api/v1/auth/accounts?summary_only=true', expect.anything())
    expect(globalThis.fetch).not.toHaveBeenCalledWith('/api/v1/auth/accounts', expect.anything())
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/v1/operations/hostMcp.status/call',
      expect.anything(),
    )
    const statusRequest = vi.mocked(globalThis.fetch).mock.calls.find(([url]) =>
      String(url) === '/api/v1/operations/hostMcp.status/call')
    expect(JSON.parse(String(statusRequest?.[1]?.body)).arguments.include_models).toBe(false)
    const urls = vi.mocked(globalThis.fetch).mock.calls.map(([url]) => String(url))
    const subscriptionsIndex = urls.indexOf('/api/v1/operations/hostMcp.subscriptions/call')
    expect(subscriptionsIndex).toBeGreaterThan(-1)
    for (const fastPath of [
      '/api/v1/operations/tracker.activeTasksAll/call',
      '/api/v1/operations/tracker.agentStatsAll/call',
      '/api/v1/health',
      '/api/v1/auth/accounts?summary_only=true',
      '/api/v1/operations/hostMcp.status/call',
    ]) {
      const fastIndex = urls.indexOf(fastPath)
      expect(fastIndex).toBeGreaterThan(-1)
      expect(fastIndex).toBeLessThan(subscriptionsIndex)
    }
    const guide = service.get('a[href="https://stackos.flowmonkey.io/getting-started"]')
    expect(guide.text()).toContain('Getting started')
    expect(guide.attributes('target')).toBe('_blank')
    expect(guide.attributes('rel')).toBe('noopener noreferrer')
  })

  it('shares an in-flight service check, reports failure, retries and refreshes the rail from Overview', async () => {
    let finish!: (result: Response) => void
    const health = vi.fn<() => Promise<Response>>()
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(json({ db_status: 'degraded', version: '1.0.3' }))
      .mockResolvedValueOnce(json({ db_status: 'ok', version: '3.0.0' }))
    globalThis.fetch = vi.fn(async (url, init) => String(url) === '/api/v1/health' ? health() : defaultFetch(String(url), init)) as typeof fetch
    const wrapper = await mountHome(true)
    const trigger = wrapper.get<HTMLButtonElement>('.rail-about button')
    function expectStatus(caption: string, detail: string) {
      expect(trigger.get('.truncate').text()).toBe(caption)
      expect(trigger.attributes('aria-label')).toBe('Local service ' + caption)
      const description = wrapper.get('#' + trigger.attributes('aria-describedby'))
      expect(description.attributes('role')).toBe('status')
      expect(description.text()).toBe(detail)
    }
    trigger.element.focus()
    expectStatus('…', 'Checking…')
    expect(trigger.attributes('title')).toContain('Checking')
    await trigger.trigger('click')
    await flushPromises()
    expect(health).toHaveBeenCalledOnce()
    finish(json({}, 503))
    await flushPromises()
    const service = new DOMWrapper(document.body).get('[role="dialog"]')
    expect(service.get('[role="alert"]').text()).toContain('Service unreachable')
    expectStatus('Offline', 'Service unreachable')
    await service.findAll('button').find(button => button.text() === 'Try again')!.trigger('click')
    await flushPromises()
    expectStatus('Warning', 'Storage degraded · v1.0.3')
    expect(service.text()).toContain('Storage degraded')
    await service.findAll('button').find(button => button.text() === 'Close')!.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(trigger.element)
    await wrapper.get('.ui-page-header [aria-label="Refresh"]').trigger('click')
    await flushPromises()
    expect(health).toHaveBeenCalledTimes(3)
    expectStatus('v3.0.0', 'Running')
    expect(trigger.attributes('title')).toContain('Running')
  })

  it('shows every allowance window in Pacific time and the same values in the inspector', async () => {
    const periods = ['2026-01-02T00:30:00Z', '2026-07-02T00:30:00Z', null]
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('hostMcp.subscriptions')
      ? json({ checked_at: '2026-01-01T18:30:00Z', readings: { codex: { plan: 'Test', meters: [0.1, 10, 0].map((remaining_percent, i) => ({
          remaining_percent, resets_at: periods[i], scope: 'Model ' + i,
        })) } } }) : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    for (const selector of ['li[aria-label="Codex"]', '[role="dialog"]']) {
      const region = wrapper.get(selector)
      expect(region.findAll('[role="meter"]').map(node => node.attributes('aria-valuenow'))).toEqual(['0.1', '10', '0'])
      expect(region.findAll('[role="meter"] canvas[aria-hidden="true"]')).toHaveLength(3)
      expect(region.findAll('.app-meter.low')).toHaveLength(2)
      expect(region.text()).toContain('0.1% left')
      expect(region.text()).toContain('99.9% used')
      expect(region.text()).toMatch(/Jan 1,? 4:30 PM/)
      expect(region.text()).toMatch(/Jul 1,? 5:30 PM/)
      expect(region.text()).toContain('Reset unavailable')
      if (selector.startsWith('li')) await region.get('[aria-label="Manage Codex"]').trigger('click')
    }
  })

  it('reads both pages without a row limit and restores the exact filtered graph origin', async () => {
    const records = Array.from({ length: 11 }, (_, i) => activeTaskFixture({
      id: i + 1, title: 'Quarterly project ' + i, key: 'project-' + i, delivery: null,
    }))
    globalThis.fetch = vi.fn(async (input, init) => {
      if (!String(input).includes('tracker.activeTasksAll')) return defaultFetch(String(input), init)
      return JSON.parse(String(init?.body)).arguments.after_id
        ? json(activeTasksFixture(null, records.slice(7)))
        : json({ ...activeTasksFixture(null, records.slice(0, 7)), next_cursor: 7 })
    }) as typeof fetch
    const wrapper = await mountHome()
    const list = () => wrapper.get('[aria-label="Active tasks"]')
    expect(list().findAll('a')).toHaveLength(11)
    expect(wrapper.get('[aria-label="Current work"]').text()).toContain('11 in progress')
    expect(wrapper.findAll('[aria-label="Task queues"]')).toHaveLength(1)
    const progress = list().findAll('[role="progressbar"][aria-label="Tickets complete"]')
    expect(progress).toHaveLength(11)
    expect(progress[0]!.attributes('aria-valuetext')).toBe('2 of 7')
    expect(progress[0]!.element.childElementCount).toBe(1)
    const search = () => list().get<HTMLInputElement>('input[aria-label="Search tasks"]')
    await wrapper.get('.work-choice.active').trigger('click')
    await search().setValue('Quarterly project 10')
    expect(wrapper.get('[aria-label="Current work"]').text()).toContain('11 in progress')
    expect(list().findAll('a')).toHaveLength(1)
    await list().get('a').trigger('click')
    await flushPromises()
    expect(wrapper.vm.$route.fullPath).toBe('/projects/1/tasks?view=graph&task=project-10')
    wrapper.vm.$router.back()
    await flushPromises()
    expect(wrapper.get('.work-choice.active').attributes('aria-pressed')).toBe('true')
    expect(search().element.value).toBe('Quarterly project 10')
    expect(list().findAll('a')).toHaveLength(1)
    expect(document.activeElement).toBe(list().get('a').element)
    await list().get('.task-preview').trigger('click')
    await list().findAll('a').find(item => item.text() === 'Open graph')!.trigger('click')
    await flushPromises()
    expect(wrapper.vm.$route.fullPath).toBe('/projects/1/tasks?view=graph&task=project-10')
    wrapper.vm.$router.back()
    await flushPromises()
    expect(search().element.value).toBe('Quarterly project 10')
    expect(document.activeElement).toBe(list().get('.task-preview').element)
    await list().findAll('button').find(button => button.text() === 'Clear filters')!.trigger('click')
    expect(list().findAll('a')).toHaveLength(11)
  })

  it('orders sections and keeps lifetime work independent of Usage date and project visibility', async () => {
    globalThis.fetch = vi.fn(async (input, init) => defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    try {
      expect(wrapper.findAll('[aria-label="System status"], [aria-label="Active tasks"], [aria-label="Agent activity"], [aria-label="Connected tools"]').map(node => node.attributes('aria-label')))
        .toEqual(['Active tasks', 'Agent activity', 'Connected tools'])
      const active = wrapper.get('[aria-label="Active tasks"]')
      const before = active.text()
      const calls = () => vi.mocked(globalThis.fetch).mock.calls.filter(([url]) => String(url).includes('tracker.activeTasksAll')).length
      const reads = calls()
      const usage = wrapper.findComponent({ name: 'AgentActivitySection' })
      usage.vm.$emit('filters', { start_date: '2026-11-02', end_date: '2026-11-05' })
      await flushPromises()
      await wrapper.findAll('[role="tab"]').find(button => button.text() === 'Archived')!.trigger('click')
      await flushPromises()
      expect(calls()).toBe(reads)
      expect(active.text()).toBe(before)
      expect(wrapper.text()).not.toContain('Tickets by status')
      expect(wrapper.text()).not.toContain('Latest tracked work')
      expect(globalThis.fetch).toHaveBeenCalledWith('/api/v1/operations/tracker.agentStatsAll/call',
        expect.objectContaining({ body: expect.stringContaining('"is_active":false') }))
      await active.get('a').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Task graph')
      expect(wrapper.vm.$route.fullPath).toBe('/projects/1/tasks?view=graph&task=active-work')
    } finally { wrapper.unmount() }
  })

  it('shows an honest empty active list while retaining the other sections', async () => {
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('tracker.activeTasksAll')
      ? json(activeTasksFixture(null, [])) : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    try {
      expect(wrapper.text()).toContain('No tasks are in progress.')
      expect(wrapper.find('[aria-label="Agent activity"]').exists()).toBe(true)
      expect(wrapper.find('[aria-label="Connected tools"]').exists()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('keeps registrations visible while quota loads, fails and succeeds on Refresh', async () => {
    let finish!: (response: Response) => void
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('hostMcp.subscriptions')
      ? new Promise<Response>(resolve => { finish = resolve })
      : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    try {
      const connections = wrapper.get('[aria-label="AI tool connections"]')
      const codex = connections.get('li[aria-label="Codex"]')
      expect(codex.text()).toContain('Connected')
      expect(codex.text()).toContain('Checking quota')
      finish(json({}, 503)); await flushPromises()
      expect(connections.text()).toContain('Couldn’t refresh subscription quotas')
      expect(codex.text()).toContain('Quota unavailable')
      await connections.get('button').trigger('click')
      finish(json({ checked_at: '2091-11-18T18:48:00Z', readings: {
        codex: { plan: 'ChatGPT Pro', meters: [] },
        'claude-code': { plan: null, meters: [
          { scope: 'First', remaining_percent: 25.1, resets_at: '2091-11-19T12:00:00Z' },
          { scope: 'Second', remaining_percent: 25, resets_at: '2091-11-20T18:00:00Z' },
          { scope: 'Third', remaining_percent: 5.1, resets_at: null },
          { scope: 'Fourth', remaining_percent: 5, resets_at: null },
          { scope: 'Fifth', remaining_percent: 100, resets_at: null },
          { scope: 'Sixth', remaining_percent: 0, resets_at: null },
        ] },
        'claude-desktop': { plan: 'Wrong host plan', meters: [] },
        hermes: { plan: 'Wrong host plan', meters: [] },
      } })); await flushPromises()
      expect(connections.text()).not.toContain('Couldn’t refresh')
      expect(codex.text()).toContain('ChatGPT Pro')
      expect(codex.text()).toContain('Quota unavailable')
      expect(codex.find('[role="meter"]').exists()).toBe(false)
      expect(connections.text()).not.toContain('Wrong host plan')
      const claude = connections.get('li[aria-label="Claude Code"]')
      expect(claude.findAll('[role="meter"]').map(meter => meter.attributes('aria-valuenow')))
        .toEqual(['25.1', '25', '5.1', '5', '100', '0'])
      expect(claude.get('[role="meter"]').attributes('aria-valuetext')).toBe('25.1% left, 74.9% used')
      expect(claude.findAll('.app-meter').map(meter => meter.classes().includes('low')))
        .toEqual([false, false, true, true, false, true])
      expect(claude.findAll('.meter-value > span').map(label => label.text())).toEqual([
        '74.9% used', '75% used', '94.9% used', '95% used', '0% used', '100% used',
      ])
      expect(claude.findAll('.meter-heading').map(el => el.text())).toMatchObject([
        expect.stringMatching(/First.*Resets/), expect.stringMatching(/Second.*Resets/),
        ...['Third','Fourth','Fifth','Sixth'].map(label => expect.stringMatching(new RegExp(label + '.*Reset unavailable'))),
      ])
      expect(claude.findAll('time').map(time => time.attributes('datetime'))).toEqual([
        '2091-11-19T12:00:00Z', '2091-11-20T18:00:00Z',
      ])
    } finally { wrapper.unmount() }
  })

  it('shows quota with unknown registration when the initial host-status read fails', async () => {
    globalThis.fetch = vi.fn(async (input, init) => String(input).includes('hostMcp.status')
      ? json({}, 503) : defaultFetch(String(input), init)) as typeof fetch
    const wrapper = await mountHome()
    try {
      const codex = wrapper.get('li[aria-label="Codex"]')
      expect(codex.text()).toContain('Status unavailable')
      expect(codex.text()).toContain('24%')
      expect(codex.text()).not.toContain('Connected')
    } finally { wrapper.unmount() }
  })

  it('renders fast desktop AI-tool connection status in user-facing language', async () => {
    globalThis.fetch = vi.fn(async (input, init) => defaultFetch(String(input), init)) as typeof fetch
    const hostStatuses = vi.fn(async () => ({
      ok: false,
      items: [
        host({}),
        host({
          host_key: 'claude-code',
          display_name: 'Claude Code',
          status: 'absent',
          connection_state: 'unavailable',
          status_label: 'Not detected',
          ok: true,
          available: false,
          repair: 'Install the Claude Code CLI to register this host.',
        }),
        host({
          host_key: 'claude-desktop',
          display_name: 'Claude Desktop',
          status: 'restart_required',
          connection_state: 'restart_required',
          status_label: 'Restart needed',
          ok: false,
          available: true,
          blocking: true,
          needs_restart: true,
        }),
        host({
          host_key: 'antigravity',
          display_name: 'Antigravity',
          status: 'available_unregistered',
          connection_state: 'available',
          status_label: 'Available',
          ok: true,
          available: true,
        }),
        host({
          host_key: 'hermes',
          display_name: 'Hermes',
          status: 'available_unregistered',
          connection_state: 'available',
          status_label: 'Available',
          message: 'Hermes is available. Choose a profile to connect to StackOS.',
          ok: true,
          available: true,
        }),
        host({
          host_key: 'grok',
          display_name: 'Grok',
          status: 'available_unregistered',
          connection_state: 'available',
          status_label: 'Available',
          ok: true,
          available: true,
        }),
      ],
    }))
    const installOrRepair = vi.fn(async () => ({ ok: true }))
    const restartService = vi.fn(async () => ({ ok: true }))
    const runDoctor = vi.fn(async () => ({ ok: true, parsed: { info: { mcp_hosts: [host({})] } } }))
    Object.defineProperty(window, 'stackosDesktop', {
      configurable: true,
      value: {
        status: vi.fn(),
        installOrRepair,
        restartService,
        runDoctor,
        hostStatuses,
        checkForUpdates: vi.fn(),
        downloadUpdate: vi.fn(),
        installUpdate: vi.fn(),
        updateState: vi.fn(),
      },
    })

    const wrapper = await mountHome(true)

    await vi.waitFor(() => expect(wrapper.text()).toContain('AI tool connections'))
    expect(hostStatuses).toHaveBeenCalledTimes(1)
    expect(hostStatuses).toHaveBeenCalledWith({ includeModels: false })
    expect(wrapper.get('.connected-count').attributes('title')).toEqual(
      '1 connected · 3 available · 1 needs attention · 1 not detected',
    )
    expect(wrapper.text()).toContain('Connected')
    expect(wrapper.text()).toContain('Not detected')
    expect(wrapper.text()).toContain('Restart needed')
    expect(wrapper.text()).toContain('Available')
    const connections = wrapper.get('[aria-label="AI tool connections"]')
    expect(connections.findAll('ul > li')).toHaveLength(6)
    expect(connections.findAll('h3').map(heading => heading.text())).toEqual([
      'Codex', 'Claude Code', 'Claude Desktop', 'Antigravity', 'Hermes', 'Grok Build',
    ])
    expect(connections.findAll('img').map(image => image.attributes('src'))).toEqual([
      '/images/openai.webp', '/images/claude-code.webp', '/images/claude.webp',
      '/images/antigravity.png', '/images/hermes.webp', '/images/grok.png',
    ])
    const claude = connections.get('li[aria-label="Claude Code"]')
    expect(claude.text()).toContain('Not detected')
    expect(claude.text()).toContain('Install the Claude Code CLI')
    expect(claude.text()).toContain('Claude Max')
    expect(claude.text()).toContain('86%')
    expect(claude.findAll('time')).toHaveLength(2)
    expect(claude.get('[aria-label="Claude Code Fable allowance remaining"]').attributes('aria-valuenow')).toBe('14')
    expect(connections.get('li[aria-label="Claude Desktop"]').text()).toContain('Restart needed')
    expect(connections.get('li[aria-label="Hermes"]').text()).toContain('Choose a profile')
    for (const name of ['Claude Desktop', 'Antigravity', 'Hermes']) {
      const card = connections.get(`li[aria-label="${name}"]`)
      expect(card.find('[role="meter"]').exists()).toBe(false)
      expect(card.find('time').exists()).toBe(false)
      expect(card.get('.app-cell').classes()).toContain('compact')
    }
    await wrapper.get('.rail-about button[aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    const service = new DOMWrapper(document.body).get('[role="dialog"]')
    expect(service.findAll('.ui-sidepanel__body button').filter(button => !button.attributes('aria-haspopup')).map((button) => button.text())).toEqual([
      'Refresh',
      'Restart',
      'Run doctor',
      'Install or repair',
    ])
    expect(service.text()).not.toContain('System details')
    const checked = connections.get('time[datetime="2091-11-18T18:48:00Z"]')
    expect(checked.text()).toContain('Nov 18, 2091')
    expect(checked.text()).toContain(new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles', timeZoneName: 'short' }).format(Date.parse(checked.attributes('datetime')!)))
    expect(restartService).not.toHaveBeenCalled()
    expect(runDoctor).not.toHaveBeenCalled()
    expect(installOrRepair).not.toHaveBeenCalled()
    const action = (name: string) => service.findAll('button').find(button => button.text() === name)!.trigger('click')
    await action('Run doctor')
    await flushPromises()
    expect(runDoctor).toHaveBeenCalledOnce()
    expect(connections.findAll('h3').map(heading => heading.text())).toEqual(['Codex'])
    await action('Install or repair')
    expect(installOrRepair).not.toHaveBeenCalled()
    await new DOMWrapper(document.body).get('.ui-dialog__footer').findAll('button').find(button => button.text() === 'Install or repair')!.trigger('click')
    await flushPromises()
    expect(installOrRepair).toHaveBeenCalledOnce()
    expect(hostStatuses).toHaveBeenCalledTimes(2)
    expect(connections.findAll('ul > li')).toHaveLength(6)
    await action('Restart')
    await flushPromises()
    expect(restartService).toHaveBeenCalledOnce()
    expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/health'))).toHaveLength(4)
  })
})

async function mountHome(shell = false) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: HomeView }, { path: '/projects/:id/tasks', component: { template: '<div>Task graph</div>' } }],
  })
  await router.push('/')
  await router.isReady()
  const wrapper = mount(
    shell ? App : { template: '<RouterView />' },
    {
      attachTo: document.body,
      global: {
        plugins: [router, createPinia()],
        stubs: { teleport: !shell, DesktopUpdatePrompt: true, TicketStatusChart: true, AgentActivityChart: true, DeliveryTrendChart: true },
      },
    },
  )
  await flushPromises()
  return wrapper
}

function defaultFetch(url: string, init?: RequestInit): Response | Promise<Response> {
  if (url.includes('/api/v1/context/timeline/stream')) {
    return new Promise<Response>((_resolve, reject) => {
      const abort = () => reject(new DOMException('Aborted', 'AbortError'))
      if (init?.signal?.aborted) {
        abort()
        return
      }
      init?.signal?.addEventListener('abort', abort, { once: true })
    })
  }
  if (url.includes('hostMcp.listAccounts')) return json({ hosts: {} })
  if (url.includes('tracker.deliveryCapacity')) return json({ scope: 'project', projects: [1, 2].map(id => ({ project_id: id, project_name: `Project ${id}`, project_slug: `project-${id}`, configured_limit: 3, running_count: 1, queued_count: 0 })), supported_min: 1, supported_max: 32 })
  if (url === '/api/v1/operations/tracker.agentStatsAll/call') return json(agentStatsFixture({ project_id: null, ...JSON.parse(String(init?.body)).arguments }))
  if (url.includes('tracker.activeTasksAll')) return json(activeTasksFixture())
  if (url === '/api/v1/auth/accounts?summary_only=true') return json({ accounts: [], providers: [], summary_only: true })
  if (url.includes('hostMcp.subscriptions')) return json({
    checked_at: '2091-11-18T18:48:00Z',
    readings: {
      codex: { plan: 'ChatGPT Pro', meters: [{ scope: 'Weekly', remaining_percent: 76, resets_at: null }] },
      'claude-code': { plan: 'Claude Max', meters: [
        { scope: 'All models', remaining_percent: 55, resets_at: '2091-11-20T15:59:59.999Z' },
        { scope: 'Fable', remaining_percent: 14, resets_at: '2091-11-20T16:00:00.004Z' },
      ] },
      antigravity: null,
    },
  })
  if (url === '/api/v1/operations/hostMcp.status/call') {
    return json({
      ok: true,
      items: [
        host({}),
        host({ host_key: 'claude-code', display_name: 'Claude Code' }),
        host({ host_key: 'claude-desktop', display_name: 'Claude Desktop' }),
        host({ host_key: 'antigravity', display_name: 'Antigravity' }),
        host({ host_key: 'hermes', display_name: 'Hermes' }),
        host({ host_key: 'grok', display_name: 'Grok' }),
      ],
    })
  }
  if (url === '/api/v1/health') {
    return json({
      db_status: 'ok',
      scheduler_running: true,
      version: '1.0.3',
      daemon_uptime_s: 120,
    })
  }
  return json({})
}

function host(overrides: Record<string, unknown>) {
  return {
    host_key: 'codex',
    surface: 'shared-config',
    status: 'registered_current',
    message: 'host status message',
    ok: true,
    available: true,
    advisory: false,
    blocking: false,
    needs_restart: false,
    command: [],
    config_path: null,
    repair: null,
    warnings: [],
    display_name: 'ChatGPT / Codex',
    connection_state: 'connected',
    status_label: 'Connected',
    ...overrides,
  }
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}
