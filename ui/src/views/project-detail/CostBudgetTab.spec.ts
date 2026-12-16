// Smoke tests for CostBudgetTab.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import { useProjectsStore } from '@/stores/projects'
import CostBudgetTab from './CostBudgetTab.vue'

const ORIG_FETCH = globalThis.fetch
const wrappers: ReturnType<typeof mount>[] = []
const costFor = (input: unknown, total_usd = 7) => ({ project_id: 1, month: new URL(String(input), 'http://localhost').searchParams.get('month'), by_integration: { dataforseo: total_usd }, total_usd,
  period_start: `${new URL(String(input), 'http://localhost').searchParams.get('month')}-01T00:00:00Z`, period_end: '2026-12-01T00:00:00Z' })
async function open() {
  const router = mountTab()
  await router.isReady()
  const wrapper = mount(CostBudgetTab, { global: { plugins: [router], stubs: { teleport: true } } })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

function mountTab() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/projects/:id/cost-budget',
        name: 'project-detail-cost-budget',
        component: CostBudgetTab,
      },
    ],
  })
  void router.push('/projects/1/cost-budget')
  return router
}

describe('CostBudgetTab', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    useProjectsStore().items = [{ id: 1, is_active: true, name: 'Project' }] as ReturnType<typeof useProjectsStore>['items']
  })
  afterEach(() => {
    wrappers.splice(0).forEach(wrapper => wrapper.unmount())
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('keeps vendor charges separate from the capped meter, including an explicit zero cap and uncapped costs', async () => {
    const caps = [
      { id: 1, project_id: 1, kind: 'dataforseo', monthly_budget_usd: 5, current_month_spend: 6, current_month_calls: 101, qps: 4, alert_threshold_pct: 75 },
      { id: 2, project_id: 1, kind: 'unknown', monthly_budget_usd: 0, current_month_spend: 0, current_month_calls: 0, qps: 2, alert_threshold_pct: 80 },
    ]
    let deny = false
    globalThis.fetch = vi.fn(async input => String(input).includes('/budgets')
      ? deny ? Response.json({ detail: 'Denied' }, { status: 403 }) : Response.json(caps)
      : Response.json({ ...costFor(input, 10), by_integration: { dataforseo: 7, other: 3 } })) as typeof fetch
    const w = await open()
    const table = w.get('table')
    expect(table.findAll('tbody tr')).toHaveLength(3)
    expect(table.text()).toContain('No cap')
    expect(table.text()).toContain('120%')
    await table.get('tbody button').trigger('click')
    expect(w.get('[role="dialog"]').text()).toContain('$7.00')
    expect(w.get('[role="dialog"]').text()).toContain('$6.00')
    expect(w.get('[role="dialog"]').text()).toContain('4 queries per second')
    deny = true
    await w.get('button').trigger('click')
    await flushPromises()
    expect(w.text()).not.toContain('$5.00')
    expect(w.text()).not.toContain('120%')
    expect(w.text()).not.toContain('No cap')
    expect(w.text()).toContain('$7.00')
  })

  it('discloses each actual monthly amount and the missing month without a fabricated zero', async () => {
    const missing = new Date()
    missing.setUTCDate(1)
    missing.setUTCMonth(missing.getUTCMonth() - 3)
    const month = missing.toISOString().slice(0, 7)
    globalThis.fetch = vi.fn(async input => {
      if (String(input).includes('/budgets')) return Response.json([])
      if (String(input).includes(month)) return Response.json({ detail: 'Offline' }, { status: 503 })
      return Response.json(costFor(input))
    }) as typeof fetch
    const w = await open()
    const history = w.get('section[aria-label="12-month history"]')
    expect(history.findAll('button[data-month]')).toHaveLength(12)
    await history.get('button[data-month="' + month + '"]').trigger('click')
    const dialog = w.get('[role="dialog"]')
    expect(dialog.text()).toContain('Unavailable')
    expect(dialog.text()).not.toContain('$0.00')
    expect(dialog.findAll('tbody tr')).toHaveLength(12)
    await dialog.get('tbody button').trigger('click')
    expect(dialog.get('h3').text()).toContain('$7.00')
  })

  it('renders the no-spend badge when total_usd=0', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url.includes('/cost')) {
        return new Response(
          JSON.stringify(costFor(input, 0)),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response(JSON.stringify({ detail: 'not found' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      })
    }) as typeof fetch
    const router = mountTab()
    await router.isReady()
    const w = mount(CostBudgetTab, { global: { plugins: [router], stubs: { teleport: true } } })
    wrappers.push(w)
    await new Promise((r) => setTimeout(r, 50))
    expect(w.text()).toContain('Current month')
    expect(w.text()).toContain('No spend recorded yet')
    expect(w.get('[aria-label="Current month spend and budget caps"]').text()).toContain('Budget caps')
  })

  it('shows unknown values while initially pending or unavailable, and accepted zero only after success', async () => {
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    globalThis.fetch = vi.fn(async () => { await pending; return Response.json({ detail: 'Unavailable' }, { status: 503 }) }) as typeof fetch
    const w = await open()
    expect(w.findAll('.ui-metric-card .ui-skeleton')).toHaveLength(4)
    expect(w.text()).not.toMatch(/\$0\.00|No budget caps|No cost history yet|No spend recorded yet/)
    release(); await flushPromises()
    expect(w.findAll('.ui-metric-card').every(card => card.text().includes('—'))).toBe(true)
    expect(w.text()).toContain('History is incomplete')
    expect(w.text()).toContain('Current spend is unavailable')
    expect(w.text()).not.toMatch(/\$0\.00|No budget caps|No cost history yet|No spend recorded yet/)
    globalThis.fetch = vi.fn(async input => Response.json(String(input).includes('/budgets') ? [] : costFor(input, 0))) as typeof fetch
    await w.get('button').trigger('click'); await flushPromises()
    expect(w.text()).toContain('$0.00')
    expect(w.text()).toContain('No budget caps')
    expect(w.text()).toContain('No cost history yet')
  })

  it('retains accepted metric/table nodes during refresh and marks failed retained history months stale', async () => {
    globalThis.fetch = vi.fn(async input => Response.json(String(input).includes('/budgets') ? [] : costFor(input))) as typeof fetch
    const w = await open()
    const table = w.get('table').element
    const metric = w.get('.ui-metric-card span.font-semibold').element
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    globalThis.fetch = vi.fn(async () => { await pending; return Response.json({ detail: 'Refresh unavailable' }, { status: 503 }) }) as typeof fetch
    await w.get('button').trigger('click'); await flushPromises()
    expect(w.get('table').element).toBe(table)
    expect(w.get('.ui-metric-card span.font-semibold').element).toBe(metric)
    expect(w.text()).toContain('$7.00')
    expect(w.text()).toContain('No budget caps')
    release(); await flushPromises()
    expect(w.text()).toContain('Showing last accepted spend')
    expect(w.text()).toContain('(stale)')
    expect(w.text()).not.toContain('No cost history yet')
    expect(w.get('table').element).toBe(table)
  })

  it('keeps the accepted zero-history presentation mounted through failure and recovery', async () => {
    globalThis.fetch = vi.fn(async input => Response.json(String(input).includes('/budgets') ? [] : costFor(input, 0))) as typeof fetch
    const w = await open()
    const history = w.get('section[aria-label="12-month history"]')
    const empty = history.get('.ui-empty-state').element
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    globalThis.fetch = vi.fn(async input => {
      if (String(input).includes('/budgets')) return Response.json([])
      await pending
      return Response.json({ detail: 'History refresh failed' }, { status: 503 })
    }) as typeof fetch
    await w.get('button').trigger('click'); await flushPromises()
    expect(history.get('.ui-empty-state').element).toBe(empty)
    release(); await flushPromises()
    expect(history.get('.ui-empty-state').element).toBe(empty)
    expect(history.findComponent({ name: 'UiSparkline' }).exists()).toBe(false)
    expect(history.text()).toContain('History is incomplete')
    globalThis.fetch = vi.fn(async input => Response.json(String(input).includes('/budgets') ? [] : costFor(input, 0))) as typeof fetch
    await w.get('button').trigger('click'); await flushPromises()
    expect(history.get('.ui-empty-state').element).toBe(empty)
    expect(history.text()).not.toContain('History is incomplete')
  })
})
