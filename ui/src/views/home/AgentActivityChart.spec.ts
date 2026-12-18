import { DOMWrapper, enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { getDatasetClipArea } from 'chart.js/helpers'
import { nextTick } from 'vue'
import { ref } from 'vue'
import { usageFeedKey } from '@/composables/useUsageFeed'
import type { UsageFeedState } from '@/lib/usageUpdates'
import AgentActivityChart from './AgentActivityChart.vue'
import DeliveryTrendChart from './DeliveryTrendChart.vue'
import AgentActivitySection from './AgentActivitySection.vue'
import { deliveryMetrics } from '@/lib/deliveryTrends'
import { agentStatsFixture, emptyDeliveryTrendsFixture, groupedAgentStatsFixture } from './agentStatsFixtures'
import { localActivityFilters } from '@/lib/agentActivity'

enableAutoUnmount(afterEach)
const frame = () => new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
const mocks = vi.hoisted(() => ({
  created: vi.fn(), updated: vi.fn(), destroyed: vi.fn(),
  // Two categories with a 10px gutter on either side of a 200px canvas.
  dayAt: vi.fn<(pixel: number) => number | undefined>(pixel => Math.floor((pixel - 10) / 90)),
}))
vi.mock('chart.js', () => ({
  Chart: class {
    static register = vi.fn()
    data: unknown
    options: unknown
    scales = { x: { left: 10, right: 190, getValueForPixel: mocks.dayAt } }
    constructor(_canvas: unknown, config: { data: unknown; options: unknown }) { this.data = config.data; this.options = config.options; mocks.created(config) }
    update = mocks.updated
    resize = vi.fn()
    destroy = mocks.destroyed
  }, BarController: {}, BarElement: {}, CategoryScale: {}, LinearScale: {}, LineController: {}, LineElement: {}, PointElement: {}, Filler: {},
}))
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); vi.restoreAllMocks(); vi.unstubAllGlobals(); delete document.documentElement.dataset.theme })

function measureCanvas(canvas: HTMLCanvasElement) {
  vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 200 } as DOMRect)
  vi.spyOn(canvas.parentElement!, 'clientWidth', 'get').mockReturnValue(200)
  return vi.spyOn(canvas.parentElement!, 'clientHeight', 'get').mockReturnValue(100)
}

describe('Chart inspection lifetime', () => {
  it.each(['tokens', 'trends'] as const)('animates %s data updates without replay on focus, metric/scope changes, or reconnect', async kind => {
    const cancel = vi.fn(), animate = vi.fn(() => ({ cancel, onfinish: null }))
    Object.defineProperty(HTMLCanvasElement.prototype, 'animate', { configurable: true, value: animate })
    const fixture = agentStatsFixture()
    const feed = ref<UsageFeedState>({ status: 'live', receivedAt: Date.now() })
    const options = { global: { provide: { [usageFeedKey as symbol]: feed } } }
    const token = kind === 'tokens' ? mount(AgentActivityChart, { ...options, props: { days: fixture.daily, totals: fixture.totals, timezone: 'UTC' } }) : null
    const trend = kind === 'trends' ? mount(DeliveryTrendChart, { ...options, props: { metric: deliveryMetrics[0], totals: fixture.delivery_trends.totals, days: [{ ...fixture.delivery_trends.totals, date: '2026-11-06' }] } }) : null
    const wrapper = token ?? trend!
    await frame(); expect(animate).not.toHaveBeenCalled()
    if (token) {
      const days = structuredClone(fixture.daily); days[0]!.reported_usage.output = (days[0]!.reported_usage.output ?? 0) + 10
      await token.setProps({ days })
    } else if (trend) {
      const day = structuredClone(fixture.delivery_trends.totals); day.completed_tasks.total += 1
      await trend.setProps({ days: [{ ...day, date: '2026-11-06' }] })
    }
    await frame(); expect(animate).toHaveBeenCalledOnce()
    animate.mockClear(); mocks.updated.mockClear()
    await wrapper.get('canvas').trigger('focus'); await frame()
    expect(animate).not.toHaveBeenCalled(); expect(mocks.updated).not.toHaveBeenCalled()
    feed.value = { ...feed.value, status: 'reconnecting' }; await nextTick(); await frame()
    expect(cancel).toHaveBeenCalledOnce()
    if (token) await token.setProps({ days: structuredClone(fixture.daily) })
    else await trend!.setProps({ days: [{ ...fixture.delivery_trends.totals, date: '2026-11-06' }] })
    await frame(); expect(animate).not.toHaveBeenCalled()
    feed.value = { ...feed.value, status: 'live' }; await nextTick()
    if (token) await token.findAll('.activity-chart__metrics button')[1]!.trigger('click')
    else await trend!.setProps({ metric: deliveryMetrics[1] })
    await frame(); expect(animate).not.toHaveBeenCalled()
    wrapper.unmount()
    delete (HTMLCanvasElement.prototype as unknown as { animate?: unknown }).animate
  })
  it.each(['tokens', 'trends'] as const)('retains %s keyboard selection across pointer exit until Escape or blur', async kind => {
    const fixture = agentStatsFixture()
    fixture.daily.push({ ...structuredClone(fixture.daily[0]!), date: '2026-11-07' })
    const wrapper = kind === 'tokens'
      ? mount(AgentActivityChart, { attachTo: document.body, props: { days: fixture.daily, totals: fixture.totals, timezone: 'UTC' } })
      : mount(DeliveryTrendChart, { attachTo: document.body, props: { metric: deliveryMetrics[2], totals: fixture.delivery_trends.totals, days: ['2026-11-06', '2026-11-07'].map(date => ({ ...fixture.delivery_trends.totals, date })) } })
    const canvas = wrapper.get('canvas')
    const plot = wrapper.get(kind === 'tokens' ? '.activity-chart__plot' : '.delivery-trend__plot')
    measureCanvas(canvas.element)
    await frame()
    ;(canvas.element as HTMLCanvasElement).focus()
    await canvas.trigger('keydown', { key: 'End' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await plot.trigger('mouseleave')
    expect(document.activeElement).toBe(canvas.element)
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await canvas.trigger('mousemove', { clientX: 1 })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await canvas.trigger('keydown', { key: 'Escape' })
    await plot.trigger('mouseleave')
    await canvas.trigger('mousemove', { clientX: 1 })
    expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    await canvas.trigger('keydown', { key: 'Home' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-06')
    await canvas.trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await canvas.trigger('keydown', { key: 'ArrowLeft' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-06')
    ;(canvas.element as HTMLCanvasElement).blur()
    await nextTick()
    expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
    await canvas.trigger('mousemove', { clientX: 150 })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await plot.trigger('mouseleave')
    expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
  })
})

describe('Daily tokens', () => {
  it('keeps combined dataset quantities exact and only gives positive components a minimum visible mark', async () => {
    const fixture = agentStatsFixture()
    const quantities = [[30, 40, 30], [1, 1000000, 2], [0.001, 1, 0.002], [0, 0, 0], [null, null, 7]]
    fixture.daily = quantities.map(([input, cache, output], index) => {
      const day = structuredClone(fixture.daily[0]!)
      day.date = `2026-11-0${index + 1}`
      Object.assign(day.reported_usage, { remaining_input: input, cache_read: cache, output })
      return day
    })
    const before = structuredClone(fixture)
    vi.spyOn(window, 'getComputedStyle').mockReturnValue({ getPropertyValue: (name: string) => name, fontFamily: 'sans-serif' } as CSSStyleDeclaration)
    const wrapper = mount(AgentActivityChart, { props: { days: fixture.daily, totals: fixture.totals, timezone: 'UTC' } })
    await frame()
    const config = mocks.created.mock.calls[0]![0]
    expect(config.data.datasets.map((item: { label: string }) => item.label)).toEqual(['Input', 'Cache', 'Output'])
    expect(config.data.datasets.map((item: { stack: string }) => item.stack)).toEqual(['tokens', 'tokens', 'tokens'])
    expect(config.options.scales.x.stacked).toBe(true)
    expect(config.options.scales.y.stacked).toBe(true)
    expect(config.data.datasets.map((item: { backgroundColor: string }) => item.backgroundColor)).toEqual(['--chart-ink', '--chart-red', '--token-output'])
    config.data.datasets.forEach((item: { data: unknown[]; minBarLength?: number }, index: number) => {
      expect(item.data).toEqual(quantities.map(row => row[index]))
      expect(item.minBarLength).toBeUndefined()
    })
    const bars = config.data.datasets.map(() => quantities.map((_, index) => ({ x: index * 10, width: 8, y: 100, base: 100, height: 0 })))
    const painted = { data: config.data, chartArea: { top: 0 }, scales: { y: { getPixelForValue: (value: number) => 100 - value / 10000 } }, getDatasetMeta: (index: number) => ({ data: bars[index] }) }
    config.plugins[0].afterDatasetsUpdate(painted)
    quantities.forEach((row, index) => {
      let base = 100
      row.forEach((value, metric) => {
        const bar = bars[metric][index]
        expect(bar.x).toBe(index * 10) // one column per date
        if (value != null && value > 0) {
          expect(bar.base).toBe(base)
          expect(bar.height).toBeGreaterThanOrEqual(2)
          expect(bar.y).toBeGreaterThanOrEqual(0)
          expect(bar.y).toBe(base - bar.height)
          base = bar.y
        } else expect(bar.height).toBe(0)
      })
    })
    expect(bars.map((items: { height: number }[]) => items[1]!.height)).toEqual([2, 96, 2])
    expect(config.data.datasets.map((item: { data: unknown[] }) => item.data)).toEqual([0, 1, 2].map(index => quantities.map(row => row[index])))
    await wrapper.get('canvas').trigger('focus')
    await wrapper.get('canvas').trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.get('[role="tooltip"]').text()).toMatch(/Input1.*Cache1,000,000.*Output2/)
    await wrapper.findAll('.activity-chart__metrics button')[1]!.trigger('click'); await frame()
    const chart = mocks.updated.mock.contexts.at(-1) as { data: { datasets: { minBarLength?: number }[] } }
    expect(chart.data.datasets).toHaveLength(1)
    const retainedBars = structuredClone(bars)
    config.plugins[0].afterDatasetsUpdate(painted)
    expect(bars).toEqual(retainedBars)
    expect(fixture).toEqual(before)
  })
  it('selects All/Input/Cache/Output without summing incomplete splits or fetching', async () => {
    const fixture = agentStatsFixture()
    fixture.daily[0]!.reported_usage = { ...fixture.daily[0]!.reported_usage, total: 158, input: 150, remaining_input: 20, cache_read: 80, output: 8, input_with_unknown_cache: 50 }
    const wrapper = mount(AgentActivityChart, { props: { days: fixture.daily, totals: fixture.totals, timezone: 'UTC' } })
    await frame()
    expect(mocks.created.mock.calls[0]![0].data.datasets.map((item: { data: unknown }) => item.data)).toEqual([[20], [80], [8]])
    expect(mocks.created.mock.calls[0]![0].data.datasets[0].maxBarThickness).toBe(46)
    const buttons = wrapper.findAll('.activity-chart__metrics button')
    expect(buttons.map(button => button.text())).toEqual(['All 100', 'Input 30', 'Cache 40', 'Output 30'])
    for (const [index, expected] of [[1, 20], [2, 80], [3, 8]]) {
      await buttons[index!]!.trigger('click'); await frame()
      const chart = mocks.updated.mock.contexts.at(-1) as { data: { datasets: { data: number[] }[] } }
      expect(chart.data.datasets[0]!.data).toEqual([expected])
    }
    await wrapper.get('canvas').trigger('focus')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('Total: 158')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('50 input tokens with unknown cache split')
    expect(wrapper.find('details').exists()).toBe(false)
    expect(wrapper.find('table').exists()).toBe(false)
  })
  it('preserves measured zero, missing buckets and exact visible keyboard/pointer values', async () => {
    const fixture = agentStatsFixture()
    fixture.daily.push({ ...fixture.undated, date: '2026-11-07', by_agent: [], by_model: [], by_agent_model: [] })
    fixture.daily[0]!.reported_usage.total = 0
    fixture.daily[0]!.reported_usage.remaining_input = 0
    const wrapper = mount(AgentActivityChart, { attachTo: document.body, props: { days: fixture.daily, totals: fixture.totals, timezone: 'UTC' } })
    measureCanvas(wrapper.get('canvas').element)
    await frame()
    const config = mocks.created.mock.calls[0]![0]
    expect(config.data.datasets[0].data).toEqual([0, null])
    const canvas = wrapper.get('canvas')
    ;(canvas.element as HTMLCanvasElement).focus(); await nextTick()
    expect(wrapper.get('[role="tooltip"]').text()).toContain('Total: 0')
    await canvas.trigger('keydown', { key: 'End' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('Total: N/A')
    await canvas.trigger('keydown', { key: 'Home' })
    await canvas.trigger('mousemove', { clientX: 100 })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-06')
    ;(canvas.element as HTMLCanvasElement).blur(); await canvas.trigger('mousemove', { clientX: 100 })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2026-11-07')
    await wrapper.get('.activity-chart__plot').trigger('mouseleave')
    expect(wrapper.find('[role="tooltip"]').exists()).toBe(false)
  })
  it('bounds year preparation and skips geometry updates for pointer/focus selection', async () => {
    const fixture = agentStatsFixture()
    const days = Array.from({ length: 365 }, (_, index) => ({ ...fixture.daily[0]!, date: new Date(Date.UTC(2025, 0, index + 1)).toISOString().slice(0, 10) }))
    const wrapper = mount(AgentActivityChart, { props: { days, totals: fixture.totals, timezone: 'UTC' } })
    await frame()
    const config = mocks.created.mock.calls[0]![0]
    expect(config.data.datasets[0].data).toHaveLength(365)
    expect(config.options.animation).toBe(false); expect(config.options.responsive).toBe(false)
    mocks.updated.mockClear()
    await wrapper.get('canvas').trigger('focus'); await wrapper.get('canvas').trigger('keydown', { key: 'End' }); await frame()
    expect(mocks.updated).not.toHaveBeenCalled()
    expect(wrapper.get('[role="tooltip"]').text()).toContain('2025-12-31')
    mocks.destroyed.mockClear()
    wrapper.unmount(); expect(mocks.destroyed).toHaveBeenCalledOnce()
  })
})

describe('Compact delivery trends', () => {
  it.each([7, 90])('keeps full acceptance dots at all four plot edges over %i days', async length => {
    vi.stubGlobal('devicePixelRatio', 1.25)
    const totals = emptyDeliveryTrendsFixture().totals
    Object.assign(totals.first_review_acceptance, { accepted: 3, reviewed: 4, rate: 0.75 })
    const rates = Array.from({ length }, (_, i) => i < 2 || i === 3 ? 1 : i === length - 1 ? 0 : null)
    const days = rates.map((rate, i) => ({
      ...totals, date: new Date(Date.UTC(2026, 0, i + 1)).toISOString().slice(0, 10),
      first_review_acceptance: { ...totals.first_review_acceptance, accepted: rate ?? 0, reviewed: rate === null ? 0 : 1, rate },
    }))
    const wrapper = mount(DeliveryTrendChart, { props: { metric: deliveryMetrics[2], totals, days } })
    const canvas = wrapper.get('canvas').element
    vi.spyOn(canvas.parentElement!, 'clientWidth', 'get').mockReturnValue(109)
    vi.spyOn(canvas.parentElement!, 'clientHeight', 'get').mockReturnValue(43)
    await frame()
    const config = mocks.created.mock.calls[0]![0]
    expect(config.data.datasets[0]).toMatchObject({ data: rates, spanGaps: false })

    // Resolve the actual Chart.js layout and dataset clip. jsdom has no raster canvas.
    const { Chart, BasicPlatform, registerables } = await vi.importActual<typeof import('chart.js')>('chart.js')
    Chart.register(...registerables)
    vi.spyOn(Chart.prototype, 'draw').mockImplementation(() => {})
    vi.spyOn(canvas, 'getContext').mockReturnValue({
      canvas, measureText: () => ({ width: 10 }), setTransform() {}, save() {}, restore() {}, resetTransform() {}, clearRect() {},
    } as unknown as CanvasRenderingContext2D)
    const chart = new Chart(canvas, { ...config, platform: BasicPlatform })
    try {
      expect(chart.currentDevicePixelRatio).toBe(1.25)
      expect(chart.scales.y).toMatchObject({ min: 0, max: 1 })
      const meta = chart.getDatasetMeta(0)
      expect(meta.data).toHaveLength(length)
      expect(meta.data[0]!.x).toBe(chart.chartArea.left)
      expect(meta.data[length - 1]!.x).toBe(chart.chartArea.right)
      const clip = getDatasetClipArea(chart, meta)
      const right = canvas.width / chart.currentDevicePixelRatio
      const bottom = canvas.height / chart.currentDevicePixelRatio
      for (const [i, point] of meta.data.entries()) {
        expect(point).toMatchObject({ skip: rates[i] === null })
        if (rates[i] === null) continue
        const extent = point.options.radius + point.options.borderWidth / 2
        expect(extent).toBe(length === 7 ? 3 : 1.9)
        expect(point.y).toBe(rates[i] === 1 ? chart.chartArea.top : chart.chartArea.bottom)
        expect(Math.min(point.x, right - point.x, point.y, bottom - point.y)).toBeGreaterThanOrEqual(extent)
        if (clip) expect(Math.min(point.x - clip.left, clip.right - point.x, point.y - clip.top, clip.bottom - point.y)).toBeGreaterThanOrEqual(extent)
      }
    } finally { chart.destroy() }
  })
  it('retains a partial first-review denominator without qualifiers in text, titles or keyboard details', async () => {
    const totals = emptyDeliveryTrendsFixture().totals
    totals.first_review_acceptance = { accepted: 50, reviewed: 75, rate: 50 / 75, coverage: { status: 'partial', recorded: 75, unavailable: 2 } } as typeof totals.first_review_acceptance
    const before = structuredClone(totals)
    const wrapper = mount(DeliveryTrendChart, { props: { metric: deliveryMetrics[2], totals, days: [{ ...totals, date: '2026-11-01' }] } })
    await frame()
    expect(wrapper.get('.delivery-trend__note').text()).toBe('50 of 75 tickets')
    await wrapper.get('canvas').trigger('focus')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('50 of 75 tickets')
    expect(wrapper.html()).not.toMatch(/Partial|coverage warning/i)
    expect(totals).toEqual(before)
  })
  it('renders all six year-long widgets from one projection with bounded series and reduced-motion-safe options', async () => {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({ matches: query === '(prefers-reduced-motion: reduce)', addEventListener: vi.fn(), removeEventListener: vi.fn() })))
    expect(window.matchMedia('(prefers-reduced-motion: reduce)').matches).toBe(true)
    const fixture = agentStatsFixture()
    fixture.delivery_trends.daily = Array.from({ length: 365 }, (_, index) => ({ ...structuredClone(fixture.delivery_trends.totals), date: new Date(Date.UTC(2025, 0, index + 1)).toISOString().slice(0, 10) }))
    fixture.daily = fixture.delivery_trends.daily.map(day => ({ ...structuredClone(fixture.daily[0]!), date: day.date }))
    const wrapper = mount(AgentActivitySection, { props: { summary: fixture, loading: false, error: null, filters: { start_date: '2025-01-01', end_date: '2025-12-31', timezone: 'UTC', group_by: fixture.group_by } } })
    await frame()
    expect(mocks.created).toHaveBeenCalledTimes(7)
    for (const [config] of mocks.created.mock.calls) {
      expect(config.data.datasets).toHaveLength(config.data.datasets[0].label === 'Input' ? 3 : 1)
      expect(config.data.datasets[0].data).toHaveLength(365)
      expect(config.options.animation).toBe(false)
      expect(config.options.responsive).toBe(false)
      if (config.type === 'bar') expect(config.data.datasets[0].clip).toBeUndefined()
    }
    expect(wrapper.findAll('canvas')).toHaveLength(7)
  })
  it('retains recorded stop incidents even when earlier provenance is unavailable', async () => {
    const totals = emptyDeliveryTrendsFixture().totals
    totals.stops = { total: 2, coverage: { status: 'unavailable', recorded: 0, unavailable: 1, issues: ['retained_revision_history_only'] } } as typeof totals.stops
    const wrapper = mount(DeliveryTrendChart, { props: { metric: deliveryMetrics[4], totals, days: [{ ...totals, date: '2026-11-01' }] } })
    await frame()
    expect(wrapper.get('.delivery-trend__total').text()).toBe('2')
    expect(wrapper.get('.delivery-trend__note').text()).toBe('History unavailable')
    expect(mocks.created.mock.calls[0]![0].data.datasets[0].data).toEqual([2])
    await wrapper.get('canvas').trigger('focus')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('Earlier history is unavailable')
    expect(wrapper.get('[role="tooltip"]').text()).not.toContain('retained_revision_history_only')
  })
  it('uses the period weighted rate and keeps no-review dates as gaps', async () => {
    const totals = emptyDeliveryTrendsFixture().totals
    totals.first_review_acceptance = { accepted: 1, reviewed: 3, rate: 1 / 3, coverage: { status: 'complete', recorded: 3, unavailable: 0 } } as typeof totals.first_review_acceptance
    const days = [
      { ...structuredClone(totals), date: '2026-11-01' },
      { ...emptyDeliveryTrendsFixture().totals, date: '2026-11-02' },
    ]
    const wrapper = mount(DeliveryTrendChart, { props: { metric: deliveryMetrics[2], totals, days } })
    await frame()
    expect(wrapper.get('.delivery-trend__total').text()).toBe('33%')
    expect(wrapper.get('.delivery-trend__note').text()).toBe('1 of 3 tickets')
    const config = mocks.created.mock.calls[0]![0]
    expect(config.type).toBe('line'); expect(config.data.datasets[0].spanGaps).toBe(false)
    expect(config.data.datasets[0].data).toEqual([1 / 3, null])
    await wrapper.get('canvas').trigger('focus'); await wrapper.get('canvas').trigger('keydown', { key: 'End' })
    expect(wrapper.get('[role="tooltip"]').text()).toContain('N/A')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('0 of 0 tickets')
  })
  it('keeps unavailable counts distinct from zero and shows exact partial summed task time', async () => {
    const totals = emptyDeliveryTrendsFixture().totals
    totals.work_time.total_seconds = 66240
    totals.work_time.coverage = { status: 'partial', recorded: 4, unavailable: 1, issues: ['missing invocation bounds'] } as typeof totals.work_time.coverage
    const wrapper = mount(DeliveryTrendChart, { props: { metric: deliveryMetrics[5], totals, days: [{ ...totals, date: '2026-11-01' }] } })
    await frame()
    expect(wrapper.get('.delivery-trend__total').text()).toBe('18h 24m')
    expect(wrapper.get('.delivery-trend__note').text()).toBe('18h 24m per day')
    await wrapper.get('canvas').trigger('focus')
    expect(wrapper.get('[role="tooltip"]').text()).toContain('66,240 seconds of summed task work time')
    expect(wrapper.html()).not.toMatch(/Partial|missing invocation bounds/)
    totals.completed_tasks.coverage.status = 'unavailable' as typeof totals.completed_tasks.coverage.status
    await wrapper.setProps({ metric: deliveryMetrics[0], totals: structuredClone(totals) }); await frame()
    expect(wrapper.get('.delivery-trend__total').text()).toBe('N/A')
  })
})

describe('Usage detail actions', () => {
  const overlay = () => new DOMWrapper(document.body).get('[role="dialog"]')
  const close = async () => {
    await document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
  }
  function report() {
    const summary = groupedAgentStatsFixture('agent_model')
    const trends = summary.delivery_trends.totals
    Object.assign(trends.first_review_acceptance, { accepted: 1, reviewed: 3, rate: 1 / 3 })
    summary.delivery_trends.daily = [
      { ...structuredClone(trends), date: '2026-11-06' },
      { ...emptyDeliveryTrendsFixture().totals, date: '2026-11-07' },
    ]
    summary.delivery_trends.daily[1]!.completed_tasks.total = 9
    summary.daily.push({ ...summary.undated, date: '2026-11-07', by_agent: [], by_model: [], by_agent_model: [] })
    return mount(AgentActivitySection, { attachTo: document.body, props: {
      summary, loading: false, error: null, filters: { ...localActivityFilters(), group_by: summary.group_by },
    } })
  }
  it('keeps refresh feedback above the chart and shows a retry below only on failure', async () => {
    const wrapper = report()
    const caption = wrapper.get('.activity-chart__gaps')
    expect(caption.text()).toContain('1 of 2 days reported')
    expect(wrapper.find('.usage-note').exists()).toBe(false)
    await wrapper.setProps({ loading: true })
    expect(wrapper.get('.agent-activity__heading [role="status"]').text()).toContain('Updating usage')
    expect(wrapper.get('.activity-chart__gaps').element).toBe(caption.element)
    expect(wrapper.find('.usage-note').exists()).toBe(false)
    await wrapper.setProps({ loading: false, error: 'Refresh failed' })
    await wrapper.get('.usage-status button').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
    await wrapper.setProps({ error: null })
    expect(wrapper.find('.usage-note').exists()).toBe(false)
  })
  it('opens the weighted denominator and all six exact daily metrics and keeps empty token days separate', async () => {
    const wrapper = report()
    await wrapper.get('[aria-label="How first-review acceptance is calculated"]').trigger('click')
    await flushPromises()
    expect(overlay().text()).toContain('1 of 3 reviewed tickets')
    expect(overlay().text()).toContain('first')
    await close()
    await wrapper.get('[data-metric="work_time"] button').trigger('click')
    await flushPromises()
    expect(overlay().get('h2').text()).toBe('Daily usage')
    expect(overlay().findAll('thead th')).toHaveLength(7)
    const rows = overlay().findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('33%')
    expect(rows[1]!.text()).toContain('9')
    expect(rows[1]!.text()).toContain('N/A')
    await overlay().findAll('button').find(button => button.text() === 'Tokens')!.trigger('click')
    expect(overlay().findAll('thead th')).toHaveLength(5)
    expect(overlay().findAll('tbody tr')[0]!.text()).toContain('600')
    expect(overlay().findAll('tbody tr')[1]!.text()).toContain('No records')
    await close()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })
  it('opens the selected chart day via keyboard, navigates and closes with focus intact', async () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
    const wrapper = report()
    const chart = wrapper.get<HTMLCanvasElement>('.activity-chart canvas')
    measureCanvas(chart.element)
    chart.element.focus()
    await chart.trigger('keydown', { key: 'End' })
    await chart.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(overlay().get('h2').text()).toContain('Nov 7')
    expect(overlay().get('[aria-label="Next day"]').attributes('aria-disabled')).toBe('true')
    expect(overlay().text()).toContain('9')
    expect(overlay().text()).toContain('No recorded usage')
    await overlay().get('[aria-label="Previous day"]').trigger('click')
    expect(overlay().get('h2').text()).toContain('Nov 6')
    expect(overlay().text()).toContain('600 tokens')
    await overlay().get('[aria-label="Next day"]').trigger('keydown', { key: 'ArrowRight' })
    expect(overlay().get('h2').text()).toContain('Nov 7')
    await close()
    expect(document.activeElement).toBe(chart.element)
    expect(mocks.created).not.toHaveBeenCalled()
    expect(wrapper.get('.activity-chart [role="tooltip"]').text()).toContain('2026-11-06')
    await chart.trigger('click', { clientX: 150 })
    await flushPromises()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    vi.advanceTimersToNextFrame()
    expect(mocks.created.mock.calls.some(([config]) => config.data.datasets[0].label === 'Input')).toBe(true)
    await chart.trigger('click', { clientX: 150 })
    await flushPromises()
    expect(overlay().get('h2').text()).toContain('Nov 7')
  })
  it('ignores stale dates, stale layout and invalid scale results until a current hit', async () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
    const day = agentStatsFixture().daily[0]!
    const days = (dates: string[]) => dates.map(date => ({ ...day, date }))
    const wrapper = mount(AgentActivityChart, { props: { days: days(['2026-11-06', '2026-11-07']), timezone: 'UTC' } })
    const canvas = wrapper.get('canvas')
    const height = measureCanvas(canvas.element)
    vi.advanceTimersToNextFrame()
    await canvas.trigger('focus')
    await wrapper.setProps({ days: days(['2026-11-08', '2026-11-09']) })
    await canvas.trigger('click', { clientX: 150 })
    expect(wrapper.emitted('inspect')).toBeUndefined()
    vi.advanceTimersToNextFrame()
    height.mockReturnValue(140)
    window.dispatchEvent(new Event('resize'))
    await canvas.trigger('click', { clientX: 150 })
    expect(wrapper.emitted('inspect')).toBeUndefined()
    expect(mocks.dayAt).not.toHaveBeenCalled()
    vi.advanceTimersToNextFrame()
    for (const invalid of [undefined, NaN, Infinity, -1, 0.5, 2]) {
      mocks.dayAt.mockReturnValueOnce(invalid)
      await canvas.trigger('click', { clientX: 150 })
    }
    expect(wrapper.emitted('inspect')).toBeUndefined()
    await canvas.trigger('click', { clientX: 198 })
    expect(wrapper.emitted('inspect')).toEqual([['2026-11-09']])
  })
  it('keeps touch scrubbing separate from taps before and after paint', async () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
    const wrapper = report()
    const canvas = wrapper.get<HTMLCanvasElement>('.activity-chart canvas')
    measureCanvas(canvas.element)
    canvas.element.focus()
    const tap = async (scrub: boolean) => {
      await canvas.trigger('pointerdown', { pointerType: 'touch', clientX: scrub ? 40 : 150 })
      if (scrub) await canvas.trigger('pointermove', { pointerType: 'touch', clientX: 150 })
      await canvas.trigger('pointerup', { pointerType: 'touch', clientX: 150 })
      await canvas.trigger('click', { clientX: 150 })
      await flushPromises()
    }
    await tap(false)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    vi.advanceTimersToNextFrame()
    await tap(true)
    expect(wrapper.get('.activity-chart [role="tooltip"]').text()).toContain('2026-11-07')
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    await tap(false)
    expect(overlay().get('h2').text()).toContain('Nov 7')
  })
  it('ranks by the selected field, preserves measured zero and handles absent splits and partial groups', async () => {
    const wrapper = report()
    const summary = groupedAgentStatsFixture('agent_model')
    const usage = summary.rows.map(row => row.reported_usage)
    Object.assign(usage[0]!, { remaining_input: 5, cache_read: 95 })
    Object.assign(usage[1]!, { remaining_input: 200, cache_read: 0 })
    Object.assign(usage[2]!, { remaining_input: null, cache_read: null, input_with_unknown_cache: 300 })
    Object.assign(summary.totals.reported_usage, { remaining_input: 205, cache_read: 95, input_with_unknown_cache: 300 })
    await wrapper.setProps({ summary })
    const rows = () => wrapper.findAll('.agent-activity__row')
    expect(rows()[0]!.text()).toContain('Agent B')
    expect(rows()[0]!.text()).toContain('50%')
    await wrapper.findAll('.activity-chart__metrics button')[2]!.trigger('click')
    expect(rows().map(row => row.get('.agent-activity__row-value').text())).toEqual(['95', '0', 'N/A'])
    expect(rows()[0]!.text()).toContain('100%')
    expect(rows()[1]!.text()).toContain('0%')
    expect(rows()[2]!.text()).not.toContain('%')
    expect(wrapper.text()).toContain('300 input tokens with unknown cache split')
    await rows()[0]!.trigger('click'); await flushPromises()
    expect(overlay().text()).toContain('Token breakdown')
    expect(overlay().text()).toContain('Cache tokens')
    await overlay().get('input').setValue('Agent B')
    expect(overlay().findAll('tbody tr')).toHaveLength(1)
    await overlay().get('input').setValue('nobody')
    expect(overlay().text()).toContain('No matching usage')
    await overlay().findAll('button').find(button => button.text() === 'Clear search')!.trigger('click')
    expect(overlay().findAll('tbody tr')).toHaveLength(3)
    await overlay().findAll('button').find(button => button.text() === 'Agent')!.trigger('click')
    expect(wrapper.emitted('filters')).toEqual([[{ group_by: 'agent' }]])
    await wrapper.setProps({ summary: null, error: 'Access denied' })
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    await wrapper.setProps({ summary, error: null })
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })
})
