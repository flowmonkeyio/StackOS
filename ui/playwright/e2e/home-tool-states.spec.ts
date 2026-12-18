import { createProject, expect, test } from '../helpers'
import { ready } from '../routes'

test('Home aligns unequal quota windows and keeps older measurements separate from connection state', async ({ page, daemon }) => {
  await createProject(daemon, { name: 'Tools', slug: 'tools', domain: 'tools.example.org' })
  await page.addInitScript(() => localStorage.setItem('cs:theme', 'dark'))
  const account = { email: 'alex.lee@example.org', account_ref: crypto.randomUUID(), identity_status: 'verified' }
  const desired = { account_ref: account.account_ref, revision: 7 }
  const selections = { codex: desired, 'claude-code': { account_ref: null, revision: 0 } }
  const older = '2026-12-18T07:27:00Z'
  const current = '2026-12-18T20:38:00Z'
  await page.clock.setFixedTime(new Date(current))
  const codex = { plan: 'ChatGPT Pro', meters: [{ scope: 'Weekly', remaining_percent: 28, resets_at: '2026-12-24T06:06:00Z' }] }
  const claude = { plan: 'Claude Max', meters: [
    { scope: '5-hour', remaining_percent: 88, resets_at: '2026-12-18T10:50:00Z' },
    { scope: 'All models including Claude Opus and Sonnet', remaining_percent: 87.25, resets_at: '2026-12-23T19:00:00Z' },
  ] }
  let partial = false
  let connected = 2
  await page.route('**/operations/hostMcp.status/call', route => {
    const items = ['codex', 'claude-code', 'claude-desktop', 'antigravity', 'hermes', 'grok'].map((host_key, index) => {
      const available = index < connected
      return { host_key, display_name: ['Codex', 'Claude Code', 'Claude Desktop', 'Antigravity', 'Hermes', 'Grok'][index],
        available, ok: true, connection_state: available ? 'connected' : 'unavailable' }
    })
    return route.fulfill({ json: { items } })
  })
  await page.route('**/operations/hostMcp.listAccounts/call', route => route.fulfill({
    json: { hosts: connected ? { codex: { accounts: [account], desired, pending_enrollment: null } } : {} },
  }))
  await page.route('**/operations/hostMcp.subscriptions/call', route => route.fulfill({
    json: { checked_at: partial ? current : older, selections,
      readings: !connected ? {} : connected === 6 ? { codex, 'claude-code': claude, grok: codex, antigravity: claude }
        : { codex, 'claude-code': partial ? null : claude } },
  }))
  await page.goto('/')
  const panel = page.getByRole('region', { name: 'AI tool connections' })
  const refresh = panel.getByRole('button', { name: 'Refresh AI tools' })
  await expect(panel.getByRole('meter')).toHaveCount(3)
  await expect(panel.getByRole('button', { name: 'Codex account: ' + account.email })).toBeVisible()
  await ready(page)
  await page.evaluate(() => document.fonts.ready)
  const card = (name: string) => panel.getByRole('listitem', { name, exact: true })
  const cached = card('Claude Code').locator('.meter-value .cached-reading')
  await expect(cached).toHaveCount(0)
  const widths = [1440, 1280, 960, 390, 320]
  const geometry = () => card('Claude Code').evaluate(root => {
    const box = root.getBoundingClientRect()
    return [box.height, ...Array.from(root.querySelectorAll('.app-meter, .meter-value strong, .reset'),
      node => node.getBoundingClientRect().top - box.top)]
  })
  const initial = new Map<number, number[]>()
  for (const width of widths) {
    await page.setViewportSize({ width, height: 925 })
    initial.set(width, await geometry())
  }
  partial = true
  await refresh.click()
  await expect(panel.locator('.checked time')).toHaveAttribute('datetime', current)
  await expect(panel.getByRole('meter')).toHaveCount(3)
  await expect(panel.locator('.connected-count')).toHaveText('2 connected')
  await expect(panel.getByRole('list', { name: 'Not detected on this device' }).getByRole('listitem')).toHaveCount(4)
  await expect(panel).not.toContainText('Last read')
  await expect(cached).toHaveCount(2)
  await expect(cached.first()).toBeVisible()
  await expect(cached.first()).toHaveAttribute('title', /Cached quota from Dec 17.*11:27 PM PST/)
  await expect(cached.last()).toHaveAccessibleName(/Cached quota from Dec 17.*11:27 PM PST/)
  await expect(card('Codex').locator('.cached-reading')).toHaveCount(0)
  await expect(panel.getByText('Reset passed')).toBeVisible()
  for (const width of widths) {
    await page.setViewportSize({ width, height: 925 })
    expect(await geometry(), 'Cached card geometry at ' + width).toEqual(initial.get(width))
    await expect(cached.last().locator('svg')).toBeVisible()
    const first = await card('Codex').getByRole('meter').boundingBox()
    const second = await card('Claude Code').getByRole('meter').first().boundingBox()
    expect(first!.x).toEqual(second!.x)
    const gap = await card('Codex').evaluate(el => el.querySelector('[role="meter"]')!.getBoundingClientRect().top -
      el.querySelector('h3')!.getBoundingClientRect().bottom)
    expect(gap).toBeLessThan(32)
    expect(await panel.evaluate(root => root.scrollWidth <= root.clientWidth + 1)).toBe(true)
  }
  await panel.getByRole('button', { name: 'Manage Claude Code' }).click()
  const detail = page.getByRole('dialog', { name: 'Tool details' })
  await expect(detail).toContainText(/Dec 17.*11:27 PM PST/)
  await page.keyboard.press('Escape')
  await expect(detail).toBeHidden()
  await page.setViewportSize({ width: 1440, height: 925 })
  connected = 6
  await refresh.click()
  await expect(panel.getByRole('meter')).toHaveCount(6)
  await expect(panel.locator('.cached-reading')).toHaveCount(0)
  const paired = await panel.getByRole('meter').evaluateAll(meters => meters.map(item => item.getBoundingClientRect().y))
  expect(paired[0]).toBe(paired[1])
  expect(paired[2]).toBe(paired[4])
  await ready(page)
  connected = 0
  await refresh.click()
  await expect(panel.locator('.connected-count')).toHaveText('0 connected')
  await expect(panel.getByRole('meter')).toHaveCount(0)
  await expect(panel).not.toContainText('Quota unavailable')
  await expect(panel).not.toContainText('Resets in')
  await expect(panel.getByRole('button', { name: 'Manage Codex' })).toBeVisible()
})
