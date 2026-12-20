import type { Locator, Page } from '@playwright/test'
import type { SchemaTrackerAgentStatsOut } from '../../src/api'
import type { AgentStatsMetrics } from '../../src/lib/agentActivity'
import type { TrackerSnapshot } from '../../src/lib/task-tracker/types'
import { createProject, expect, expectHttpError, operation, test, type Daemon } from '../helpers'
import { ready } from '../routes'
import { formatTokens, groupLabel, localActivityFilters } from '../../src/lib/agentActivity'

// Synthetic recorded receipts only; no native agents, current defaults or model calls.
function receipt(role: string, outcome: string, total: number, model: string) {
  return {
    agent: 'same-name', selected_role: role, validated_outcome: outcome,
    launch: { agent: 'same-name', host_key: 'codex', model, started_at: new Date().toISOString() },
    usage: { unit: 'tokens', status: 'measured', measured: { input: total, output: 0, total, cache_read: Math.floor(total * 0.6), cache_write: 0, reasoning: 0 } },
  }
}

async function seed(daemon: Daemon, projectId: number, automatic: object) {
  await operation(daemon, 'tracker.createTask', { project_id: projectId, key: 'synthetic-stats', title: 'Synthetic statistics proof' })
  await operation(daemon, 'tracker.createTicket', { project_id: projectId, task_key: 'synthetic-stats', key: 'synthetic-receipts', title: 'Synthetic recorded attempts' })
  await operation(daemon, 'tracker.updateTicket', {
    project_id: projectId, ticket_key: 'synthetic-receipts',
    patch_json: { completion_evidence_json: { automatic_delivery: automatic } },
  })
}

const tokenFields = [
  ['All', 'total', 'total'], ['Input', 'remaining_input', 'cache_read'],
  ['Cache', 'cache_read', 'cache_read'], ['Output', 'output', 'output'],
] as const

type TokenField = typeof tokenFields[number]
function measured(data: AgentStatsMetrics, [, source, coverage]: TokenField) {
  if (!data.launch_attempts || !(data.coverage.fields?.[coverage]?.measured_attempts ?? data.coverage.usage_measured_attempts)) return null
  return data.reported_usage[source] ?? null
}

function dateText(iso: string) {
  const [year, month, day] = iso.split('-')
  return `${month}/${day}/${year}`
}

function activity(page: Page) {
  return page.getByRole('region', { name: 'Agent activity', exact: true })
}
function metric(region: Locator, label: string) {
  return region.getByRole('group', { name: 'Token metric' }).getByRole('button', { name: new RegExp('^' + label) })
}
async function group(region: Locator, label: string) {
  const button = region.getByRole('group', { name: 'Group agent usage' }).getByRole('button', { name: label, exact: true })
  await button.click()
  await expect(button).toHaveAttribute('aria-pressed', 'true')
  await expect(region).toHaveAttribute('aria-busy', 'false')
}
async function metrics(region: Locator, stats: SchemaTrackerAgentStatsOut) {
  await expect(region).toHaveAttribute('aria-busy', 'false')
  for (const field of tokenFields) {
    const label = field[0]
    const value = measured(stats.totals, field)
    const button = metric(region, label)
    await expect(button.locator('b')).toHaveText(value == null ? 'N/A' : formatTokens(value))
    const title = (label === 'All' ? 'Total' : label) + ': ' + (value == null ? 'N/A' : formatTokens(value, false) + ' tokens.')
    expect(await button.getAttribute('title')).toContain(title)
  }
}

async function breakdown(region: Locator, stats: SchemaTrackerAgentStatsOut, global: boolean, field: TokenField) {
  const page = region.page()
  const rows = stats.rows.map(row => ({ label: groupLabel(row, stats.group_by, global), value: measured(row, field) }))
    .sort((a, b) => (b.value ?? -1) - (a.value ?? -1))
  const ranking = region.getByRole('group', { name: 'Usage by ' + stats.group_by, exact: true })
  const first = rows.slice(0, 4)
  await expect(ranking.locator('.rank-name')).toHaveText(first.map(row => row.label))
  await expect(ranking.locator('.rank-num strong')).toHaveText(first.map(row => row.value === null ? 'N/A' : formatTokens(row.value)))
  const total = measured(stats.totals, field)
  for (const [i, entry] of first.entries()) {
    const fill = ranking.locator('.rank-track').nth(i).locator('i')
    if (total && entry.value) expect(await fill.evaluate(el => parseFloat(el.style.width))).toBeCloseTo(100 * entry.value / total, 3)
    else await expect(fill).toHaveCount(0)
  }
  const trigger = region.getByRole('button', { name: 'Breakdown', exact: true })
  await trigger.click()
  const table = page.getByRole('table', { name: 'Token breakdown' })
  await expect(table.locator('tbody th')).toHaveText(rows.map(item => item.label))
  await expect(table.locator('tbody td:first-of-type')).toHaveText(rows.map(({ value }) => value == null ? 'N/A' : formatTokens(value, false)))
  await page.keyboard.press('Escape')
  await expect(table).toHaveCount(0)
  await expect(trigger).toBeFocused()
}

test('synthetic receipts reconcile through actual Home and Overview, including project visibility', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Activity Proof', slug: 'activity-proof', domain: 'activity.test' })
  const archive = await createProject(daemon, { name: 'Archived Activity', slug: 'archived-activity', domain: 'archived.test' })
  const legacy = await createProject(daemon, { name: 'Legacy Activity', slug: 'legacy-activity', domain: 'legacy.test' })
  const zero = await createProject(daemon, { name: 'Measured Zero', slug: 'measured-zero', domain: 'zero.test' })
  const reset = await createProject(daemon, { name: 'Reset Only', slug: 'reset-only', domain: 'reset.test' })
  const filters = localActivityFilters()
  const first = { attempt: 1, delivery: receipt('delivery_agent', 'success', 10, 'recorded-sol'), review: receipt('review_agent', 'repair', 20, 'recorded-astra') }
  const second = { attempt: 2, delivery: receipt('delivery_agent', 'success', 30, 'recorded-sol'), review: receipt('review_agent', 'success', 40, 'recorded-astra') }
  await seed(daemon, project.id, { ...second, attempts: [first, second] })
  // A legacy missing measurement/classification creates truthful partial totals.
  await operation(daemon, 'tracker.createTicket', { project_id: project.id, task_key: 'synthetic-stats', key: 'legacy', title: 'Legacy attempt' })
  const unreported = { agent: 'legacy', launch: { host_key: 'codex', started_at: new Date().toISOString() } }
  await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: 'legacy', patch_json: { completion_evidence_json: { automatic_delivery: { attempt: 1, delivery: unreported } } } })
  await seed(daemon, archive.id, { attempt: 1, delivery: receipt('delivery_agent', 'success', 50, 'archived-model') })
  await seed(daemon, legacy.id, { attempt: 1, delivery: unreported })
  await seed(daemon, zero.id, { attempt: 1, delivery: receipt('delivery_agent', 'success', 0, 'zero-model') })
  await seed(daemon, reset.id, { attempt: 1, delivery: { ...receipt('delivery_agent', 'success', 999, 'reset-model'), usage: { status: 'unavailable', reason: 'operator_reset', measured: null } } })
  await daemon.api(`/api/v1/projects/${archive.id}`, 'PATCH', { is_active: false })
  const before = await operation(daemon, 'tracker.get', { project_id: project.id })
  const projectStats = await operation<SchemaTrackerAgentStatsOut>(daemon, 'tracker.agentStats', { project_id: project.id, ...filters })
  expect(projectStats.totals.launch_attempts).toBe(5)
  expect(projectStats.totals.reported_usage.total).toBe(100)
  expect(projectStats.totals.recorded_reviewer_rejects).toBe(1)
  expect(projectStats.totals.coverage.usage_status).toBe('partial')
  expect(projectStats.totals.coverage.classification_status).toBe('partial')
  const region = activity(page)
  const [statsResponse] = await Promise.all([
    page.waitForResponse(response => response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/v1/operations/tracker.agentStats/call'),
    page.goto(`/projects/${project.id}`),
  ])
  const scope = { project_id: project.id, timezone: filters.timezone }
  expect(statsResponse.request().postDataJSON().arguments).toMatchObject(scope)
  expect(statsResponse.ok()).toBe(true)
  expect(await statsResponse.json()).toMatchObject(scope)
  await expect(page.getByRole('heading', { level: 1, name: project.name })).toBeVisible()
  await metrics(region, projectStats)
  await ready(page)
  await expect(region.getByLabel('From', { exact: true })).toHaveValue(dateText(filters.start_date))
  await expect(region.getByLabel('Through', { exact: true })).toHaveValue(dateText(filters.end_date))
  await expect(region).not.toContainText('Automated work ·')
  await expect(region).not.toContainText(filters.timezone)
  await expect(metric(region, 'Input')).toHaveAttribute('title', 'Input: 40 tokens. Input missing for 1 attempt')
  await expect(metric(region, 'Cache')).toHaveAttribute('title', 'Cache: 60 tokens. Cache missing for 1 attempt')
  for (const field of tokenFields) {
    await metric(region, field[0]).click()
    await expect(metric(region, field[0])).toHaveAttribute('aria-pressed', 'true')
    await breakdown(region, projectStats, false, field)
  }
  for (const [name, value] of [['Through', '2099-01-02'], ['From', '2099-01-02']]) {
    const control = region.getByLabel(name, { exact: true })
    await control.fill(dateText(value))
    await control.press('Tab')
  }
  await expect(region).toContainText('No recorded usage in this date range')
  for (const [name, value] of [['From', filters.start_date], ['Through', filters.end_date]]) {
    const control = region.getByLabel(name, { exact: true })
    await control.fill(dateText(value))
    await control.press('Tab')
  }
  await metrics(region, projectStats)
  await page.goto('/')
  const visibility = region.getByRole('tablist', { name: 'Project visibility' })
  const global = (is_active: boolean | null) => operation<SchemaTrackerAgentStatsOut>(daemon, 'tracker.agentStatsAll', { is_active, ...filters })
  const activeStats = await global(true)
  await metrics(region, activeStats)
  await ready(page)
  await expect(region).not.toContainText('archived-model')
  await visibility.getByRole('tab', { name: 'All', exact: true }).click()
  const allStats = await global(null)
  expect(allStats.totals.launch_attempts).toBe(8)
  expect(allStats.totals.reported_usage.total).toBe(150)
  await metrics(region, allStats)
  await breakdown(region, allStats, true, tokenFields[0])
  await group(region, 'Agent')
  await expect(region).toContainText('Archived Activity')
  await group(region, 'Model')
  await visibility.getByRole('tab', { name: 'Archived', exact: true }).click()
  const archivedStats = await global(false)
  expect(archivedStats.totals.reported_usage.total).toBe(50)
  await metrics(region, archivedStats)
  await expect(region.locator('.rank-name')).toHaveText(['archived-model'])
  await visibility.getByRole('tab', { name: 'Active', exact: true }).click()
  await metrics(region, activeStats)
  await expect(region).not.toContainText('archived-model')
  await page.goto(`/projects/${legacy.id}`)
  await metrics(region, await operation<SchemaTrackerAgentStatsOut>(daemon, 'tracker.agentStats', { project_id: legacy.id, ...filters }))
  await expect(metric(region, 'Input').locator('b')).toHaveText('N/A')
  await page.getByRole('button', { name: /Switch project/ }).click()
  await page.getByRole('button', { name: /^Measured Zero / }).click()
  await expect(page).toHaveURL(new RegExp(`/projects/${zero.id}$`))
  await metrics(region, await operation<SchemaTrackerAgentStatsOut>(daemon, 'tracker.agentStats', { project_id: zero.id, ...filters }))
  await expect(metric(region, 'Input').locator('b')).toHaveText('0')
  await page.goto(`/projects/${reset.id}`)
  await expect(region).toContainText('No recorded usage in this date range')
  await expect(region).not.toContainText('reset-model')
  expect(await operation(daemon, 'tracker.get', { project_id: project.id })).toEqual(before)
})

async function seriesColors(region: Locator) {
  // Match actual rendered chart pixels to each key in this theme. A legend
  // alone does not prove small positive segments survived the stack.
  const keys = region.locator('.activity-chart__metrics .activity-chart__swatch')
  await expect(keys).toHaveCount(3)
  const colors = await keys.evaluateAll(nodes => nodes.map(node => getComputedStyle(node).backgroundColor))
  expect(new Set(colors).size).toBe(3)
  await expect(keys.nth(1)).not.toHaveCSS('background-image', 'none')
  const canvas = region.locator('.activity-chart canvas')
  await canvas.scrollIntoViewIfNeeded()
  await expect.poll(() => canvas.evaluate((chart: HTMLCanvasElement, colors) => {
    const readback = new OffscreenCanvas(chart.width, chart.height).getContext('2d', { willReadFrequently: true })!
    readback.drawImage(chart, 0, 0)
    const pixels = readback.getImageData(0, 0, chart.width, chart.height).data
    const pending = new Set(colors)
    for (let i = 0; i < pixels.length && pending.size; i += 4) {
      if (pixels[i + 3] === 255) pending.delete(`rgb(${pixels[i]}, ${pixels[i + 1]}, ${pixels[i + 2]})`)
    }
    return [...pending]
  }, colors)).toEqual([])
}

test('agent grouping, metric colors, unfocused hover and daily values reconcile on Home and Overview', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Grouping proof', slug: 'grouping-proof', domain: 'synthetic.test' })
  const attempts = [
    ['Agent A', 'gpt-6.1-sol', 100], ['Agent A', 'gpt-6-sol', 200], ['Agent B', 'gpt-6.1-sol', 300],
  ].map(([agent, model, total], index) => {
    const entry = receipt('delivery_agent', 'success', Number(total), String(model))
    entry.agent = entry.launch.agent = String(agent)
    // Leave one very small positive output segment in the preserved total.
    if (index === 0) { entry.usage.measured.input -= 2; entry.usage.measured.output += 2 }
    return { attempt: index + 1, delivery: entry }
  })
  await seed(daemon, project.id, { ...attempts[2], attempts })
  const filters = localActivityFilters()
  const region = activity(page)
  for (const global of [false, true]) {
    await page.goto(global ? '/' : `/projects/${project.id}`)
    const canvas = region.locator('.activity-chart canvas')
    const tooltip = region.getByRole('tooltip', { name: 'Daily usage details' })
    await expect(canvas).toBeVisible()
    await ready(page)
    await seriesColors(region)
    const size = () => canvas.evaluate(el => [el.clientWidth, el.clientHeight])
    const original = await size()
    for (const [label, group_by] of [['Model', 'model'], ['Agent', 'agent'], ['Agent + model', 'agent_model']] as const) {
      await group(region, label)
      const stats = await operation<SchemaTrackerAgentStatsOut>(daemon, global ? 'tracker.agentStatsAll' : 'tracker.agentStats', {
        ...filters, group_by, ...(global ? { is_active: true } : { project_id: project.id }),
      })
      expect(stats.rows).toHaveLength(group_by === 'agent_model' ? 3 : 2)
      expect(stats.totals.reported_usage).toMatchObject({ total: 600, remaining_input: 238, cache_read: 360, output: 2 })
      await metrics(region, stats)
      await breakdown(region, stats, global, tokenFields[0])
      expect(await size()).toEqual(original)
      await canvas.scrollIntoViewIfNeeded()
      const bounds = await canvas.boundingBox()
      await canvas.hover({ position: { x: bounds!.width - 2, y: 10 } })
      await expect(canvas).not.toBeFocused()
      await expect(tooltip.locator('strong')).toHaveText(filters.end_date)
      await expect(tooltip.locator('li b')).toHaveText(['238', '360', '2'])
      await expect(tooltip.locator('footer')).toHaveText('Total: 600')
      await page.mouse.move(0, 0)
      await expect(tooltip).toHaveCount(0)
    }
    await canvas.press('Home')
    await expect(tooltip).toContainText(filters.start_date)
    await canvas.press('End')
    await expect(tooltip).toContainText(filters.end_date)
    await canvas.press('ArrowLeft')
    await expect(tooltip).not.toContainText(filters.end_date)
    await canvas.press('ArrowRight')
    await expect(tooltip).toContainText(filters.end_date)
    await canvas.press('Enter')
    const detail = page.getByRole('dialog', { name: /Recorded usage/ })
    await expect(detail.locator('dd[title^="Total:"]')).toHaveText('600 tokens')
    await detail.getByRole('button', { name: 'Previous day' }).click()
    await expect(detail.locator('dd[title^="Total:"]')).toHaveCount(0)
    await detail.getByRole('button', { name: 'Next day' }).click()
    await expect(detail.locator('dd[title^="Output:"]')).toHaveText('2 tokens')
    await page.keyboard.press('Escape')
    await expect(canvas).toBeFocused()
    await region.getByRole('button', { name: 'Daily usage table' }).click()
    const table = page.getByRole('table', { name: 'Daily tokens' })
    const today = table.locator('tbody tr').filter({ has: page.locator('th[title="' + filters.end_date + '"]') })
    for (const title of ['Total: 600', 'Input: 238', 'Cache: 360', 'Output: 2']) {
      await expect(today.locator('td[title^="' + title + ' tokens."]')).toBeVisible()
    }
    await page.getByRole('dialog').getByRole('button', { name: 'Delivery', exact: true }).click()
    await expect(page.getByRole('table', { name: 'Daily delivery', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(table).toHaveCount(0)
  }
})

test('short identities, token keys and full active task names remain readable across widths', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Legend proof', slug: 'legend-proof', domain: 'synthetic.test' })
  const names = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot']
  const attempts = names.map((model, index) => ({ attempt: index + 1, delivery: receipt('delivery_agent', 'success', 100, model) }))
  await seed(daemon, project.id, { ...attempts.at(-1), attempts })
  const titles = ['Improve the agent onboarding guide', 'Review the December content plan', 'Inspect ' + 'long'.repeat(28)]
  for (const [i, title] of titles.entries()) {
    await operation(daemon, 'tracker.createTask', { project_id: project.id, key: 'task-' + i, status: 'in-progress', title })
  }
  const stats = await operation<SchemaTrackerAgentStatsOut>(daemon, 'tracker.agentStats', { project_id: project.id, ...localActivityFilters() })
  expect(stats.rows.map(row => row.model).sort()).toEqual(names)
  const region = activity(page)
  for (const global of [false, true]) {
    await page.goto(global ? '/' : `/projects/${project.id}`)
    await metrics(region, stats)
    await ready(page)
    await page.evaluate(() => document.fonts.ready)
    // Let Chart.js size both plots, then shrink the page while repainting is deferred.
    await page.setViewportSize({ width: 1920, height: 564 })
    const charts = region.locator('.delivery-trend__plot canvas, .activity-chart__plot canvas')
    await expect(charts).toHaveCount(7)
    await charts.first().evaluate(node => node.scrollIntoView({ block: 'start', behavior: 'instant' }))
    await expect.poll(() => charts.evaluateAll(nodes => nodes.every(node =>
      Math.abs((node as HTMLCanvasElement).width / devicePixelRatio - node.parentElement!.clientWidth) < 2))).toBe(true)
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
    await expect(charts.first()).not.toBeInViewport()
    await page.setViewportSize({ width: 1154, height: 564 })
    expect(await charts.evaluateAll(nodes => nodes.filter(node => {
      const canvas = node.getBoundingClientRect()
      const plot = node.parentElement!.getBoundingClientRect()
      return canvas.top < innerHeight || canvas.right > plot.right + 1 || canvas.bottom > plot.bottom + 1
    }).map(node => node.getAttribute('aria-label')))).toEqual([])
    // A reserved scrollbar gutter can make scrollWidth smaller than clientWidth.
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
      .toBeLessThanOrEqual(0)
    for (const width of [320, 390, 760, 960, 1280, 1536]) {
      await page.setViewportSize({ width, height: 800 })
      const active = page.getByRole('region', { name: 'Active tasks' })
      for (const title of titles) {
        const link = active.getByRole('link', { name: 'Open task graph ' + title })
        const text = link.locator('.active-task-row__title')
        await expect(text).toHaveText(title)
        await expect(text).toHaveAttribute('title', title)
        await expect.poll(() => text.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
          el.scrollHeight <= el.clientHeight + 1 && el.clientHeight > 0)).toBe(true)
      }
      await expect(region.locator('.activity-chart__metrics b')).toHaveText(['600', '240', '360', '0'])
      await expect.poll(() => region.evaluate(el => {
        const checks = el.querySelectorAll<HTMLElement>('.activity-chart__metrics, .activity-chart__metrics button, .rank-name, .usage-switch')
        return [...checks].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.textContent)
      })).toEqual([])
      await breakdown(region, stats, global, tokenFields[0])
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    }
  }
})

test('many recorded identities keep chart density stable and full labels available in both themes', async ({ page, daemon }) => {
  test.setTimeout(180_000)
  const project = await createProject(daemon, { name: 'Layout stress project', slug: 'layout-stress', domain: 'synthetic.test' })
  await operation(daemon, 'tracker.createTask', { project_id: project.id, key: 'layout-stress', title: 'Synthetic layout proof' })
  const filters = localActivityFilters()
  for (let index = 0; index < 12; index++) {
    const key = `series-${index}`
    const name = `Customer_Agent ${index} with a long preserved identity for layout verification`
    await operation(daemon, 'tracker.createTicket', { project_id: project.id, task_key: 'layout-stress', key, title: name })
    const entry = receipt(index % 2 ? 'review_agent' : 'delivery_agent', index % 3 ? 'success' : 'repair', 1_250_000_000 + index * 1000, index % 2 ? 'gpt-6-astra' : 'gpt-6.1-sol')
    entry.agent = name
    entry.launch.agent = name
    entry.launch.started_at = new Date(Date.now() - (index < 6 ? 86_400_000 : 0)).toISOString()
    await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: key, patch_json: { completion_evidence_json: { automatic_delivery: { attempt: 1, delivery: entry } } } })
  }
  const before = await operation(daemon, 'tracker.get', { project_id: project.id })
  const region = activity(page)
  for (const width of [1280, 1536]) for (const theme of ['light', 'dark'] as const) for (const global of [false, true]) {
    await page.setViewportSize({ width, height: 800 })
    await page.emulateMedia({ colorScheme: theme })
    await page.goto(global ? '/' : `/projects/${project.id}`)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const canvas = region.locator('.activity-chart canvas')
    await expect(canvas).toBeVisible()
    await ready(page)
    await page.evaluate(() => document.fonts.ready)
    await canvas.scrollIntoViewIfNeeded()
    const frame = () => region.evaluate(el => {
      const origin = el.getBoundingClientRect()
      return ['.activity-chart__plot', '.agent-activity__breakdown'].map(key => {
        const rect = el.querySelector(key)!.getBoundingClientRect()
        return [rect.x - origin.x, rect.y - origin.y, rect.width, rect.height]
      })
    })
    const start = await frame()
    for (const [label, group_by] of [['Model', 'model'], ['Agent', 'agent'], ['Agent + model', 'agent_model']] as const) {
      await group(region, label)
      const stats = await operation<SchemaTrackerAgentStatsOut>(daemon, global ? 'tracker.agentStatsAll' : 'tracker.agentStats', {
        ...filters, group_by, ...(global ? { is_active: true } : { project_id: project.id }),
      })
      expect(stats.rows).toHaveLength(group_by === 'model' ? 2 : 12)
      expect(stats.totals.reported_usage.total).toBe(15_000_066_000)
      await metrics(region, stats)
      await breakdown(region, stats, global, tokenFields[0])
      await expect.poll(frame).toEqual(start)
      if (group_by === 'agent_model') {
        const first = region.locator('.agent-activity__row').first()
        await expect(first).toHaveAttribute('title', /Customer_Agent 11 .+gpt-6-astra/)
        await first.click()
        const table = page.getByRole('table', { name: 'Token breakdown' })
        await expect(table.locator('tbody tr.hit')).toContainText('1,250,011,000')
        await expect(table.locator('details, summary')).toHaveCount(0)
        await expect(table).not.toContainText('Codex')
        await table.locator('tbody tr').last().scrollIntoViewIfNeeded()
        await expect(table.locator('tbody tr').last()).toBeInViewport()
        const search = page.getByRole('searchbox', { name: 'Filter results' })
        await search.fill('Customer_Agent 9 ')
        await expect(table.locator('tbody tr')).toHaveCount(1)
        await expect(table.locator('tbody tr')).toContainText('1,250,009,000')
        await page.keyboard.press('Escape')
        await expect(first).toBeFocused()
      }
    }
    await canvas.scrollIntoViewIfNeeded()
    await expect(canvas).not.toBeFocused()
    const box = (await canvas.boundingBox())!
    await canvas.hover({ position: { x: box.width - 2, y: 20 } })
    const tooltip = region.getByRole('tooltip', { name: 'Daily usage details' })
    await expect(tooltip.locator('li')).toHaveCount(3)
    await expect(tooltip.locator('footer')).toContainText('7,500,051,000')
    await expect(tooltip).toBeInViewport({ ratio: 1 })
    expect(await tooltip.evaluate(el => {
      const box = el.getBoundingClientRect()
      const plot = el.closest('.activity-chart__plot')!.getBoundingClientRect()
      return box.left >= plot.left && box.right <= plot.right && box.top >= plot.top && box.bottom <= plot.bottom
    })).toBe(true)
    await page.mouse.move(0, 0)
    await expect(tooltip).toHaveCount(0)
    await expect.poll(frame).toEqual(start)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  }
  expect(await operation(daemon, 'tracker.get', { project_id: project.id })).toEqual(before)
})

test('usage dialogs restore keyboard focus and scroll, grouping retains a named snapshot until retry or denial', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Disclosure scroll proof', slug: 'disclosure-scroll', domain: 'synthetic.test' })
  await seed(daemon, project.id, {
    attempt: 8,
    attempts: Array.from({ length: 8 }, (_, index) => ({
      attempt: index + 1,
      delivery: receipt('delivery_agent', 'success', 100 + index, `recorded-model-${index}`),
    })),
  })
  const region = activity(page)
  await page.setViewportSize({ width: 1280, height: 680 })
  for (const global of [false, true]) {
    await page.goto(global ? '/' : `/projects/${project.id}`)
    await expect(region.locator('.rank-name')).toHaveCount(4)
    await ready(page)
    await page.evaluate(() => document.fonts.ready)
    if (global) {
      await expect(page.getByRole('region', { name: 'AI tool connections' })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Refresh AI tools' })).toBeVisible()
    }
    for (const [name, title] of [
      ['How first-review acceptance is calculated', 'First-review acceptance'],
      ['Daily usage table', 'Daily usage'], ['Breakdown', 'Token breakdown'],
    ]) {
      const trigger = region.getByRole('button', { name, exact: true })
      const position = () => trigger.evaluate(el => [window.scrollY, el.getBoundingClientRect().top])
      await trigger.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'instant' }))
      await trigger.focus()
      await expect(trigger).toBeInViewport({ ratio: 1 })
      const original = await position()
      expect(original[0]).toBeGreaterThan(0)
      await trigger.press('Enter')
      const panel = page.getByRole('dialog', { name: title, exact: true })
      await expect(panel).toBeVisible()
      if (name === 'Breakdown') {
        await expect(panel.locator('tbody tr')).toHaveCount(8)
        await expect(panel.locator('summary,button[aria-expanded]')).toHaveCount(0)
      }
      await page.keyboard.press('Escape')
      await expect(panel).toHaveCount(0)
      await expect(trigger).toBeFocused()
      await expect.poll(position).toEqual(original)
    }

    const endpoint = global ? '/api/v1/operations/tracker.agentStatsAll/call' : '/api/v1/operations/tracker.agentStats/call'
    const rows = region.getByRole('group', { name: 'Usage by model', exact: true })
    let release!: () => void
    const pending = new Promise<void>(resolve => { release = resolve })
    expectHttpError(page, endpoint, 503)
    await page.route(url => url.pathname === endpoint, async route => {
      await pending
      await route.fulfill({ status: 503, json: { detail: 'Temporary failure' } })
    }, { times: 1 })
    await region.getByRole('group', { name: 'Group agent usage' }).getByRole('button', { name: 'Agent', exact: true }).click()
    try {
      await expect(region.getByRole('status')).toContainText('Updating grouping')
      await expect(rows).toContainText('recorded-model-7')
      await expect(region.getByRole('group', { name: 'Usage by agent', exact: true })).toHaveCount(0)
    } finally {
      release()
    }
    await expect(region.getByRole('alert')).toContainText('Previously loaded Agent activity is shown')
    await expect(rows).toContainText('recorded-model-7')
    await region.getByRole('button', { name: 'Retry', exact: true }).click()
    await expect(rows).toHaveCount(0)
    await expect(region.getByRole('group', { name: 'Usage by agent', exact: true })).toContainText('same-name')
    expectHttpError(page, endpoint, 403)
    await page.route(url => url.pathname === endpoint, route => route.fulfill({ status: 403, json: { detail: 'Denied' } }), { times: 1 })
    await region.getByRole('group', { name: 'Group agent usage' }).getByRole('button', { name: 'Model', exact: true }).click()
    await expect(region.getByRole('alert')).toBeVisible()
    await expect(region).not.toContainText('Previously loaded')
    await expect(region).not.toContainText('same-name')
    await expect(region.locator('.rank-name, .activity-chart canvas')).toHaveCount(0)
    await region.getByRole('button', { name: 'Retry', exact: true }).click()
    await expect(rows).toContainText('recorded-model-7')
  }
})

async function completed(page: Page) {
  await page.getByRole('button', { name: 'Filter tickets', exact: true }).click()
  const choice = page.getByRole('checkbox', { name: 'Complete', exact: true })
  await choice.press('Space')
  await expect(choice).toBeChecked()
  await page.getByRole('button', { name: 'Apply filters', exact: true }).click()
}

async function taskDetails(row: Locator) {
  await row.getByRole('button', { name: /^Task actions for / }).click()
  await row.page().getByRole('menuitem', { name: 'Task details' }).click()
}

async function expandTicket(dialog: Locator, title: RegExp) {
  await dialog.getByRole('button', { name: /^Tickets / }).click()
  await dialog.getByRole('button', { name: title }).click()
  await expect(dialog.getByRole('button', { name: 'Back to task', exact: true })).toBeVisible()
}

async function workMetrics(region: Locator, totals: AgentStatsMetrics) {
  for (const field of ['input', 'cache_read', 'output'] as const) {
    const source = field === 'input' ? 'remaining_input' : field
    const value = region.locator(`[data-usage-field="${field}"] dd[tabindex]`)
    if (totals.reported_usage[source] == null || !totals.launch_attempts || !totals.coverage.fields?.[field === 'input' ? 'cache_read' : field]?.measured_attempts) {
      await expect(value).toHaveText('N/A')
      await expect(value).toHaveAttribute('title', `${field === 'input' ? 'Input' : field === 'cache_read' ? 'Cache' : 'Output'}: N/A`)
      continue
    }
    await expect(value).toHaveText(formatTokens(totals.reported_usage[source]))
    await expect(value).toHaveAttribute('title', new RegExp(`${totals.reported_usage[source]!.toLocaleString('en-US')} tokens`))
  }
  await expect(region).not.toContainText('Partial')
}
async function readableMissingValues(region: Locator) {
  await expect(region.locator('.agent-usage-summary dd').filter({ hasText: 'Not reported' })).toHaveCount(0)
}
test('Work graph retains its viewport, ticket inspection and dependency selection', async ({ page, daemon }) => {

  const project = await createProject(daemon, { name: 'Graph proof', slug: 'graph-proof', domain: 'graph.test' })
  const task = { project_id: project.id, task_key: 'compile' }
  await operation(daemon, 'tracker.createTask', { project_id: project.id, key: task.task_key, title: 'Compile project' })
  await operation(daemon, 'tracker.createTicket', { ...task, key: 'build', title: 'Compile sources' })
  await operation(daemon, 'tracker.createTicket', { ...task, key: 'verify', title: 'Review output', dependency_keys: ['build'] })

  await page.goto(`/projects/${project.id}/tasks`)
  await page.getByRole('tab', { name: 'Graph' }).click()
  await expect(page).toHaveURL(/view=graph.*task=compile/)
  const graph = page.getByRole('region', { name: 'Task dependency graph' })
  const build = graph.locator('.vue-flow__node[data-id="ticket:build"]')
  const verify = graph.locator('.vue-flow__node[data-id="ticket:verify"]')
  await expect(build).toBeInViewport()
  await expect(verify).toBeInViewport()
  // A horizontal SVG line has a zero-height bounding box even with a stroke.
  const edge = graph.locator('.vue-flow__edge-path')
  await expect.poll(() => edge.evaluate(path => (path as SVGPathElement).getTotalLength())).toBeGreaterThan(0)
  await build.press('Enter')
  await expect(graph.locator('.tracker-graph-selection')).toContainText('Compile sources')
  await verify.press('Enter')
  await graph.getByRole('button', { name: 'Details', exact: true }).click()
  const panel = page.getByRole('dialog', { name: /Review output/ })
  await expect(panel).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await graph.locator('.vue-flow__controls button').last().click()
  const midpoint = await edge.evaluate(path => {
    const rect = path.getBoundingClientRect()
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 }
  })
  await page.mouse.click(midpoint.x, midpoint.y)
  await expect(graph.locator('.tracker-graph-selection')).toContainText('Selected relation')
  await graph.getByRole('button', { name: 'Clear', exact: true }).click()
  await expect(graph.locator('.tracker-graph-selection')).toHaveCount(0)
  const relation = graph.locator('.vue-flow__edge')
  await expect(relation).toHaveJSProperty('tabIndex', 0)
  await relation.focus()
  await expect(relation).toBeFocused()
  await page.keyboard.press('Space')
  await expect(graph.locator('.tracker-graph-selection')).toContainText('Selected relation')
  await completed(page)
  await expect(graph.getByText('No tickets match these filters')).toBeVisible()
  await graph.getByRole('button', { name: 'Clear graph filters' }).click()
  await expect(verify).toBeInViewport()

  const viewport = graph.locator('.vue-flow__viewport')
  const controls = graph.locator('.vue-flow__controls button')
  await expect(controls).toHaveCount(3)
  await expect(controls.last()).toBeInViewport({ ratio: 1 })
  const initial = await viewport.getAttribute('style')
  await controls.first().click()
  await expect(viewport).not.toHaveAttribute('style', initial!)
  const zoomed = await viewport.getAttribute('style')
  await graph.locator('.vue-flow__pane').hover({ position: { x: 20, y: 40 } })
  await page.mouse.wheel(0, 80)
  await expect(viewport).not.toHaveAttribute('style', zoomed!)
  await expect.poll(() => viewport.evaluate(view => {
    const key = Object.keys(sessionStorage).find(key => key.includes('tracker-graph') && key.includes('compile'))
    if (!key) return false
    const { x, y, zoom } = JSON.parse(sessionStorage.getItem(key)!)
    const matrix = new DOMMatrix(getComputedStyle(view).transform)
    return Math.abs(matrix.e - x) < 0.01 && Math.abs(matrix.f - y) < 0.01 && Math.abs(matrix.a - zoom) < 0.01
  })).toBe(true)
  const panned = await viewport.getAttribute('style')
  await page.reload()
  await expect(verify).toBeInViewport()
  await expect(viewport).toHaveAttribute('style', panned!)

  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(graph.locator('.vue-flow__minimap')).toBeInViewport({ ratio: 1 })
  await expect(graph.locator('.vue-flow__minimap-node')).toHaveCount(2)

  await verify.press('Enter')
  for (const [width, height] of [[1440, 900], [1400, 690], [960, 608]]) {
    await page.setViewportSize({ width, height })
    await expect(graph.locator('.tracker-graph-selection')).toContainText('Review output')
    await controls.last().click()
    await expect.poll(() => graph.evaluate(root => {
      const frame = root.querySelector('.tracker-flow-frame')!.getBoundingClientRect()
      const boxes = (selector: string) => [...root.querySelectorAll(selector)].map(el => el.getBoundingClientRect())
      const overlays = boxes('.tracker-graph-selection,.vue-flow__minimap,.vue-flow__controls').filter(r => r.width)
      return boxes('.vue-flow__node').filter(n => n.left >= frame.left && n.right <= frame.right && n.top >= frame.top && n.bottom <= frame.bottom &&
        overlays.every(r => n.left >= r.right || n.right <= r.left || n.bottom <= r.top || n.top >= r.bottom)).length
    })).toBe(2)
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight)).toBe(true)
  }
  await page.getByRole('button', { name: 'Task details', exact: true }).click()
  const details = page.getByRole('dialog', { name: /Compile project/ })
  await expect(details).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(details).toHaveCount(0)
  await page.getByRole('tab', { name: 'Board', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Task board', exact: true })).toBeVisible()

})

test('Work uses shared Input Cache Output through filtering, details and refresh', async ({ page, daemon }) => {

  const project = await createProject(daemon, { name: 'Work Usage Proof', slug: 'work-usage-proof', domain: 'work.test' })
  const exact = receipt('delivery_agent', 'success', 11545485, 'recorded-sol')
  exact.usage.measured = { ...exact.usage.measured, input: 11545485, cache_read: 11232768, output: 46397, total: 11591882 }
  await seed(daemon, project.id, { attempt: 1, delivery: exact })
  await operation(daemon, 'tracker.createTicket', { project_id: project.id, task_key: 'synthetic-stats', key: 'legacy', title: 'Legacy usage' })
  const unavailable = { attempt: 1, delivery: { agent: 'legacy', launch: { host_key: 'codex' } } }
  await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: 'legacy', patch_json: { completion_evidence_json: { automatic_delivery: unavailable } } })
  for (const [key, automatic] of [
    ['zero', { attempt: 1, delivery: receipt('delivery_agent', 'success', 0, 'zero-model') }],
    ['unknown', unavailable],
    ['missing-cache', { attempt: 1, delivery: { ...receipt('delivery_agent', 'success', 50, 'older-model'), usage: { unit: 'tokens', status: 'measured', measured: { input: 50, output: 0, total: 50 } } } }],
    ['empty', null],
    ['planning', null],
    ['running', unavailable],
    ['manual-empty', null],
    ['reset', { attempt: 1, delivery: { ...receipt('delivery_agent', 'success', 999, 'reset-model'), usage: { status: 'unavailable', reason: 'operator_reset', measured: null } } }],
    ['manual', { attempt: 1, delivery: receipt('delivery_agent', 'success', 520193, 'manual-fixture') }],
  ] as const) {
    await operation(daemon, 'tracker.createTask', { project_id: project.id, key, title: `Usage ${key}` })
    await operation(daemon, 'tracker.createTicket', { project_id: project.id, task_key: key, key: `${key}-ticket`, title: `Usage ${key} ticket` })
    if (automatic) {
      await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: `${key}-ticket`, patch_json: { completion_evidence_json: { automatic_delivery: automatic } } })
    }
  }
  // Persisted method identity only. No delivery jobs or native agents are started.
  const agent = { name: 'synthetic', instructions: 'Synthetic frozen identity fixture.' }
  for (const [task_key, status] of [['synthetic-stats', 'stopped'], ['zero', 'complete'], ['missing-cache', 'complete'], ['empty', 'complete'], ['planning', 'complete'], ['running', 'running']]) {
    await operation(daemon, 'tracker.updateTask', { project_id: project.id, task_key, patch_json: { metadata_json: { delivery: { status, job_ref: 'synthetic:never-execute', delivery_agent: agent, review_agent: agent } } } })
  }
  for (const [key, input, cache, output] of [['large', 181384707, 157292160, 520193], ['billion', 1250000000, 0, 0]] as const) {
    await operation(daemon, 'tracker.createTask', { project_id: project.id, key, title: `Long automated task title for ${key} usage and readable progress` })
    await operation(daemon, 'tracker.createTicket', { project_id: project.id, task_key: key, key: `${key}-ticket`, title: `Large ${key} ticket` })
    const recorded = receipt('delivery_agent', 'success', input, 'large-model')
    recorded.usage.measured = { ...recorded.usage.measured, input, cache_read: cache, output, total: input + output }
    await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: `${key}-ticket`, patch_json: { completion_evidence_json: { automatic_delivery: { attempt: 1, delivery: recorded } } } })
    await operation(daemon, 'tracker.updateTask', { project_id: project.id, task_key: key, patch_json: { metadata_json: { delivery: { status: 'complete', job_ref: 'synthetic:never-execute', delivery_agent: agent, review_agent: agent } } } })
  }
  const index = await operation<TrackerSnapshot>(daemon, 'tracker.get', { project_id: project.id, task_index_only: true, include_graph: false })
  const focused = await operation<TrackerSnapshot>(daemon, 'tracker.get', { project_id: project.id, task_key: 'synthetic-stats', include_graph: true })
  const taskTotal = focused.tasks[0]!.agent_stats!
  expect(taskTotal.reported_usage).toMatchObject({ input: 11545485, remaining_input: 312717, cache_read: 11232768, output: 46397, total: 11591882 })
  expect(taskTotal.coverage.usage_status).toBe('partial')
  expect(index.tasks.find(task => task.key === 'synthetic-stats')!.agent_stats).toEqual(taskTotal)
  expect(focused.tickets.find(ticket => ticket.key === 'synthetic-receipts')!.agent_stats!.reported_usage.total).toBe(11591882)
  const before = await operation(daemon, 'tracker.get', { project_id: project.id })
  await page.goto(`/projects/${project.id}/tasks`)
  const board = page.getByRole('region', { name: 'Task board', exact: true })
  const taskCard = (key: string) => board.locator('[data-task-key="' + key + '"] .tracker-board__card')
  const card = taskCard('synthetic-stats')
  await card.scrollIntoViewIfNeeded()
  await workMetrics(card, taskTotal)
  await expect(card.locator('dt')).toHaveText(['Input', 'Cache', 'Output'])
  await expect(card.locator('[data-usage-field="input"] dd')).toHaveText('312.72K')
  await expect(card.locator('[data-usage-field="input"] dd')).toHaveAttribute('title', 'Input: 312,717 tokens. Input missing for 1 attempt')
  await expect(card.getByLabel('Automated task delivery')).toBeVisible()
  await expect(taskCard('zero').getByLabel('Automated task delivery')).toBeVisible()
  await expect(taskCard('unknown').getByLabel('Automated task delivery')).toHaveCount(0)
  for (const theme of ['light', 'dark']) {
    await page.evaluate(theme => {
      document.documentElement.dataset.theme = theme
      document.documentElement.classList.toggle('dark', theme === 'dark')
      document.documentElement.style.colorScheme = theme
    }, theme)
    for (const key of ['large', 'billion']) {
      const large = taskCard(key)
      await large.scrollIntoViewIfNeeded()
      await workMetrics(large, index.tasks.find(task => task.key === key)!.agent_stats!)
      const dimensions = await large.evaluate(card => ({
        width: card.getBoundingClientRect().width,
        column: card.closest('.tracker-board__column')!.getBoundingClientRect().width,
        overflowing: card.scrollWidth > card.clientWidth,
      }))
      // Fluid columns reserve only a scrollbar gutter and card inset.
      expect(dimensions.width).toBeGreaterThanOrEqual(dimensions.column - 24)
      expect(dimensions.width).toBeLessThanOrEqual(dimensions.column - 6)
      expect(dimensions.overflowing).toBe(false)
      for (const value of await large.locator('dd[tabindex]').all()) {
        await expect(value).toHaveCSS('white-space', 'nowrap')
        await value.focus()
        await expect(value).toBeFocused()
        await expect(value).toHaveAttribute('title', /tokens/)
      }
      await expect(large.getByLabel('Automated task delivery')).toBeVisible()
    }

  }
  for (const key of ['zero', 'unknown', 'missing-cache', 'empty', 'reset']) {
    const task = index.tasks.find(task => task.key === key)!
    const row = taskCard(key)
    await row.scrollIntoViewIfNeeded()
    if (['unknown', 'reset'].includes(key)) await expect(row.locator('.agent-usage-summary')).toHaveCount(0)
    else await workMetrics(row, task.agent_stats!)
    await expect(row).not.toContainText('No recorded usage')
  }
  for (const width of [1280, 760]) {
    await page.setViewportSize({ width, height: 800 })
    await page.evaluate(() => document.fonts.ready)
    for (const key of ['missing-cache', 'unknown']) {
      const row = taskCard(key)
      await row.scrollIntoViewIfNeeded()
      if (key === 'unknown') await expect(row.locator('.agent-usage-summary')).toHaveCount(0)
      else await workMetrics(row, index.tasks.find(task => task.key === key)!.agent_stats!)
      await readableMissingValues(row)
    }
  }
  await page.setViewportSize({ width: 1280, height: 800 })

  await taskDetails(card)
  const dialog = page.getByRole('dialog')
  await workMetrics(dialog.getByLabel('Task total usage', { exact: true }), taskTotal)
  await dialog.getByRole('button', { name: /^Synthetic recorded attempts/ }).click()
  const own = focused.tickets.find(ticket => ticket.key === 'synthetic-receipts')!.agent_stats!
  await workMetrics(dialog.getByLabel('Ticket total usage', { exact: true }), own)

  await dialog.getByRole('button', { name: 'Back to task', exact: true }).click()
  await workMetrics(dialog.getByLabel('Task total usage', { exact: true }), taskTotal)
  await dialog.getByRole('button', { name: 'Close dialog', exact: true }).click()

  await page.goto(`/projects/${project.id}`)
  const activity = page.getByRole('region', { name: 'Agent activity', exact: true })
  await ready(page)
  await activity.getByLabel('Through', { exact: true }).fill('01/02/2099')
  await activity.getByLabel('Through', { exact: true }).press('Tab')
  await activity.getByLabel('From', { exact: true }).fill('01/02/2099')
  await activity.getByLabel('From', { exact: true }).press('Tab')
  await expect(activity).toContainText('No recorded usage in this date range')

  await page.goto(`/projects/${project.id}/tasks?view=graph&task=synthetic-stats`)
  const header = page.locator('.tracker-command-panel__usage')
  await workMetrics(header, taskTotal)
  const node = page.locator('[data-id="ticket:synthetic-receipts"] .ticket-graph-node')
  await workMetrics(node, own)
  await workMetrics(page.locator('.ticket-graph-node').filter({ hasText: 'Legacy usage' }), focused.tickets.find(ticket => ticket.key === 'legacy')!.agent_stats!)
  await node.click()
  await page.getByRole('button', { name: 'Details', exact: true }).click()
  await workMetrics(page.getByLabel('Ticket total usage', { exact: true }), own)

  await page.getByRole('button', { name: 'Close', exact: true }).last().click()
  await completed(page)
  await expect(page.locator('.ticket-graph-node')).toHaveCount(0)
  await workMetrics(header, taskTotal)
  await page.getByRole('button', { name: 'Clear graph filters' }).click()
  await expect(page.locator('.ticket-graph-node')).toHaveCount(2)
  const viewport = page.locator('.vue-flow__viewport')
  const initialViewport = await viewport.getAttribute('style')
  await page.locator('.vue-flow__controls button').first().click()
  await expect(viewport).not.toHaveAttribute('style', initialViewport!)
  const zoomedViewport = await viewport.getAttribute('style')
  const pane = await page.locator('.vue-flow__pane').boundingBox()
  expect(pane).not.toBeNull()
  await page.mouse.move(pane!.x + 20, pane!.y + 40)
  await page.mouse.wheel(0, 80)
  await expect(viewport).not.toHaveAttribute('style', zoomedViewport!)
  await workMetrics(header, taskTotal)
  const pannedViewport = await viewport.getAttribute('style')
  await page.getByRole('button', { name: 'Refresh work', exact: true }).click()
  await expect(viewport).toHaveAttribute('style', pannedViewport!)

  const toolbar = page.getByRole('toolbar', { name: 'Work view controls' })
  for (const width of [760, 900, 1024, 1280]) {
    await page.setViewportSize({ width, height: 800 })
    const modes = page.getByRole('tablist', { name: 'Work view', exact: true })
    for (const tab of ['Board', 'Graph']) await expect(modes.getByRole('tab', { name: tab, exact: true })).toBeInViewport({ ratio: 1 })
    const controls = [
      toolbar.getByLabel('Selected task', { exact: true }),
      toolbar.getByText('Automated', { exact: true }),
      toolbar.getByRole('button', { name: 'Task details', exact: true }),
      ...(['input', 'cache_read', 'output'] as const).flatMap(field => [
        header.locator(`[data-usage-field="${field}"] dt`),
        header.locator(`[data-usage-field="${field}"] dd[tabindex]`),
      ]),
    ]
    for (const control of controls) {
      await expect(control).toBeInViewport({ ratio: 1 })
      const frame = await toolbar.boundingBox()
      const box = await control.boundingBox()
      expect(frame).not.toBeNull()
      expect(box).not.toBeNull()
      expect(box!.x, `${width}px: ${await control.textContent()} left`).toBeGreaterThanOrEqual(frame!.x - 1)
      expect(box!.x + box!.width, `${width}px: ${await control.textContent()} right`).toBeLessThanOrEqual(frame!.x + frame!.width + 1)
    }
    await workMetrics(header, taskTotal)
    await toolbar.getByRole('button', { name: 'Task details', exact: true }).click()
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'Close dialog', exact: true }).click()
  }
  await page.setViewportSize({ width: 760, height: 800 })

  for (const key of ['zero', 'unknown', 'missing-cache', 'empty', 'reset']) {
    await page.goto(`/projects/${project.id}/tasks?view=graph&task=${key}`)
    if (['unknown', 'reset'].includes(key)) await expect(header).toHaveCount(0)
    else await workMetrics(header, index.tasks.find(task => task.key === key)!.agent_stats!)
  }
  // Manual work remains free of usage on every inspection path, even with measured tokens.
  await page.goto(`/projects/${project.id}/tasks`)
  const manualCard = taskCard('manual')
  await manualCard.scrollIntoViewIfNeeded()
  await expect(manualCard.locator('.agent-usage-summary')).toHaveCount(0)
  await taskDetails(manualCard)
  await expect(dialog.getByLabel('Task total usage', { exact: true })).toHaveCount(0)
  await expandTicket(dialog, /^Usage manual ticket/)
  await expect(dialog.getByLabel('Ticket total usage', { exact: true })).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Close dialog', exact: true }).click()
  await page.goto(`/projects/${project.id}/tasks?view=graph&task=manual`)
  await expect(header).toHaveCount(0)
  const manualNode = page.locator('.ticket-graph-node')
  await expect(manualNode.locator('.agent-usage-summary')).toHaveCount(0)
  await manualNode.click()
  await page.getByRole('button', { name: 'Details', exact: true }).click()
  await expect(page.getByLabel('Ticket total usage', { exact: true })).toHaveCount(0)
  expect(await operation(daemon, 'tracker.get', { project_id: project.id })).toEqual(before)
  // No native receipts (main-thread planning) and a pending native invocation:
  // fixed slots agree across all six Work consumers; manual empty stays absent.
  for (const key of ['planning', 'running', 'manual-empty']) {
    const totals = index.tasks.find(task => task.key === key)!.agent_stats!
    await page.goto(`/projects/${project.id}/tasks`)
    const row = taskCard(key)
    await row.scrollIntoViewIfNeeded()
    if (key === 'manual-empty') await expect(row.locator('.agent-usage-summary')).toHaveCount(0)
    else {
      await workMetrics(row, totals)
      await expect(row.locator('dd')).toHaveText(['N/A', 'N/A', 'N/A'])
    }
    await taskDetails(row)
    if (key === 'manual-empty') await expect(dialog.locator('.agent-usage-summary')).toHaveCount(0)
    else await workMetrics(dialog.getByLabel('Task total usage', { exact: true }), totals)
    await expandTicket(dialog, new RegExp(`^Usage ${key} ticket`))
    if (key === 'manual-empty') await expect(dialog.locator('.agent-usage-summary')).toHaveCount(0)
    else await workMetrics(dialog.getByLabel('Ticket total usage', { exact: true }), totals)
    await dialog.getByRole('button', { name: 'Close dialog', exact: true }).click()
    await page.goto(`/projects/${project.id}/tasks?view=graph&task=${key}`)
    const node = page.locator('.ticket-graph-node')
    if (key === 'manual-empty') {
      await expect(header).toHaveCount(0)
      await expect(node.locator('.agent-usage-summary')).toHaveCount(0)
    } else {
      await workMetrics(header, totals)
      await workMetrics(node, totals)
    }
    await node.click()
    await page.getByRole('button', { name: 'Details', exact: true }).click()
    if (key === 'manual-empty') await expect(page.getByLabel('Ticket total usage', { exact: true })).toHaveCount(0)
    else await workMetrics(page.getByLabel('Ticket total usage', { exact: true }), totals)
  }
  await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: 'running-ticket', patch_json: { completion_evidence_json: { automatic_delivery: { attempt: 1, delivery: receipt('delivery_agent', 'success', 100, 'recorded-sol') } } } })
  await page.goto(`/projects/${project.id}/tasks?view=graph&task=running`)
  await expect(header.locator('dd')).toHaveText(['40', '60', '0'])
  await page.getByRole('button', { name: 'Refresh work', exact: true }).click()
  await expect(header.locator('dd')).toHaveText(['40', '60', '0'])
  await operation(daemon, 'tracker.updateTicket', { project_id: project.id, ticket_key: 'synthetic-receipts', patch_json: { completion_evidence_json: { automatic_delivery: { attempt: 1, delivery: receipt('delivery_agent', 'success', 125, 'recorded-sol') } } } })
  await page.goto(`/projects/${project.id}/tasks?view=graph&task=synthetic-stats`)
  const refreshed = await operation<TrackerSnapshot>(daemon, 'tracker.get', { project_id: project.id, task_key: 'synthetic-stats', include_graph: true })
  await workMetrics(header, refreshed.tasks[0]!.agent_stats!)
  await page.getByRole('button', { name: 'Refresh work', exact: true }).click()
  await workMetrics(header, refreshed.tasks[0]!.agent_stats!)
})
