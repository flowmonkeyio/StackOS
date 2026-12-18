import type { Locator } from '@playwright/test'
import type { SchemaActiveTasksOut } from '../../src/api'
import { agentStatsFixture } from '../../src/views/home/agentStatsFixtures'
import { createProject, expect, operation, test } from '../helpers'
import { ready } from '../routes'

async function layout(table: Locator) {
  return table.evaluate(root => {
    const [row, next] = root.querySelectorAll<HTMLElement>('.active-task-row')
    const box = (element: Element) => {
      const { x, y, width, height } = element.getBoundingClientRect()
      return [x + scrollX, y + scrollY, width, height]
    }
    const cache = row.querySelector<HTMLElement>('[data-usage-field="cache_read"] dd > span')!
    const cell = (selector: string) => box(row.querySelector(selector)!)
    return {
      table: box(root), first: box(row), next: box(next), title: cell('.active-task-row__title'),
      agent: cell('.active-task-row__execution'), tickets: cell('.ticket-data'),
      status: cell('.task-state').slice(0, 2), time: cell('.task-time'),
      usage: cell('.active-task-row__usage'), cache: box(cache),
      clipped: cache.scrollWidth > cache.clientWidth + 1,
    }
  })
}

test('Home keeps task rows steady through live reads, warnings and Last agent changes', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Layout proof', slug: 'layout-proof', domain: 'layout.test' })
  for (const key of ['first', 'second']) {
    await operation(daemon, 'tracker.createTask', { project_id: project.id, key, title: 'Review ' + key, status: 'in-progress' })
  }
  const execution = {
    agent: 'sdlc_delivery', host_key: 'codex', model: 'fixture-model', ticket_key: 'fixture',
    invocation_id: 'fixture', started_at: new Date().toISOString(),
  }
  const warning = 'Waiting for verification before the next delivery can begin. Please check the recorded evidence.'
  const metrics = agentStatsFixture().totals
  metrics.reported_usage = { ...metrics.reported_usage, input: 987654351, cache_read: 987654321, total: 987654381 }
  const path = daemon.origin + '/api/v1/operations/tracker.activeTasksAll/call'
  let stopped = false
  let pending: Promise<void> | undefined
  await page.route(path, async route => {
    await pending
    // Retain the isolated daemon's real task IDs, read token and live event stream.
    const snapshot = await operation<SchemaActiveTasksOut>(daemon, 'tracker.activeTasksAll', {})
    Object.assign(snapshot.items[0], {
      delivery: { status: stopped ? 'stopped' : 'running', ticketKey: 'fixture', reason: stopped ? warning : null, stop_context: null },
      active_execution: stopped ? null : { ...execution, live_usage: null, resume_confirmed: true },
      agent_stats: { ...metrics, last_execution: stopped ? execution : null },
    })
    await route.fulfill({ json: snapshot })
  })
  await page.goto('/')
  const tasks = page.getByRole('region', { name: 'Active tasks' })
  const table = tasks.locator('.task-table')
  const first = table.locator('.active-task-row').first()
  await expect(table.locator('.active-task-row')).toHaveCount(2)
  await expect(first.locator('.usage-live-indicator')).toHaveText('Live')
  await expect(first.locator('[data-usage-field="cache_read"] dd > span')).toHaveText('987.65M')
  await ready(page)
  await page.evaluate(() => document.fonts.ready)

  for (const width of [1440, 960, 390, 320]) {
    await page.setViewportSize({ width, height: 920 })
    const before = await layout(table)
    expect(before.clipped, 'Cache at ' + width).toBe(false)
    stopped = !stopped
    let release!: () => void
    pending = new Promise(resolve => { release = resolve })
    try {
      await Promise.all([
        page.waitForRequest(path, { timeout: 5000 }),
        // A visible-page resume schedules a quiet read through the same feed as live changes.
        page.evaluate(() => document.dispatchEvent(new Event('visibilitychange'))),
      ])
      await expect(tasks).not.toContainText('Refreshing')
      expect(await layout(table)).toEqual(before)
    } finally {
      release()
    }
    await expect(first.locator('.task-state')).toHaveText(stopped ? 'Stopped' : 'Delivering')
    await expect(first.locator('.active-execution-line__agent')).toHaveText(stopped ? 'Last: Delivery' : 'Delivery')
    await expect(first.locator('.usage-live-indicator')).toHaveCount(stopped ? 0 : 1)
    if (stopped) await expect(first.locator('.active-task-row__goal')).toHaveAttribute('title', warning)
    expect(await layout(table), 'Layout after live update at ' + width).toEqual(before)
  }
})
