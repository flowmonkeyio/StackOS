import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { createProject, expect, test } from '../helpers'
import { consoleRoutes, visit } from '../routes'

test.use({ reducedMotion: 'reduce' })

const screens = [
  [320, 640], [360, 740], [390, 844], [640, 800], [768, 900], [960, 608],
  [1024, 800], [1140, 860], [1280, 800], [1440, 900], [1920, 1080],
] as const

async function fits(page: Page, width: number, height: number) {
  await page.setViewportSize({ width, height })
  await page.evaluate(() => document.fonts.ready)
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth),
    { message: `Horizontal overflow at ${width}px on ${page.url()}` }).toBeLessThanOrEqual(width)
}

async function accessible(page: Page, label: string) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  const violations = result.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => n.target) }))
  expect.soft(violations, label).toEqual([])
}

test('operational surfaces fit each viewport without horizontal page scrolling', async ({ page, daemon }) => {
  test.setTimeout(180_000)
  const project = await createProject(daemon, { name: 'Protocol Project', slug: 'protocol-project', domain: 'protocol.test' })
  for (const route of consoleRoutes(project)) {
    await visit(page, route)
    const [path] = route
    // Both dashboards group their reporting and section controls separately.
    if (path !== '/' && path !== '/projects/' + project.id) {
      const actions = page.locator('.ui-page-header__actions')
      const refresh = actions.locator(':scope > button:first-child')
      await expect(refresh, path).toHaveAccessibleName(/^Refresh /)
      await expect(refresh, path).toHaveAttribute('data-variant', 'ghost')
      await expect(actions.locator(':scope > [data-variant="primary"]:not(:last-child)'), path).toHaveCount(0)
      await expect(refresh.locator('svg'), path).toHaveCount(1)
      const offset = await refresh.evaluate(button => {
        const target = button.getBoundingClientRect()
        const icon = button.querySelector('svg')!.getBoundingClientRect()
        return Math.hypot(icon.x + icon.width / 2 - target.x - target.width / 2,
          icon.y + icon.height / 2 - target.y - target.height / 2)
      })
      expect(offset, path).toBeLessThan(1)
    }
    for (const [width, height] of screens) {
      await fits(page, width, height)
      await expect(page.getByRole('heading', { level: 1, name: route[1], exact: true })).toBeVisible()
    }
  }
})

for (const theme of ['light', 'dark']) {
  test(`WCAG checks through the real routes in ${theme} mode at phone and desktop widths`, async ({ page, daemon }) => {
    test.setTimeout(180_000)
    const project = await createProject(daemon, { name: 'Protocol Project', slug: 'protocol-project', domain: 'protocol.test' })
    await page.addInitScript(value => localStorage.setItem('cs:theme', value), theme)
    for (const route of consoleRoutes(project)) {
      for (const width of [360, 1280]) {
        await page.setViewportSize({ width, height: width === 360 ? 740 : 800 })
        await visit(page, route)
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
        await accessible(page, route[0] + ' ' + width + ' ' + theme)
      }
    }
  })
}

test('an expanded project menu keeps both ends reachable without extending the Work page', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Rail project', slug: 'rail-project', domain: 'rail.test' })
  const base = '/projects/' + project.id
  const rows = Array.from({ length: 24 }, (_, index) => ({
    id: index + 1, slug: 'page-' + index, name: 'Plugin ' + String(index + 1).padStart(2, '0'),
    enabled_for_project: true, manifest_json: { ui: { page: { sections: ['workflows'] } } },
  }))
  await page.route(url => url.pathname === '/api/v1/plugins' && url.searchParams.get('project_id') === String(project.id)
    && url.searchParams.get('compact') === 'true', route => route.fulfill({ json: rows }))
  await page.goto(base + '/tasks')
  const rail = page.getByRole('complementary', { name: 'Current project' })
  const toggle = rail.getByRole('button', { name: 'Enabled plugins' })
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const last = rail.getByRole('link', { name: 'Plugin 24' })
  const home = rail.getByRole('link', { name: 'Home', exact: true })
  const projects = rail.getByRole('link', { name: 'Projects', exact: true })
  const sizes = [[960, 608], [1140, 865], [1600, 900], [1920, 1080]] as const
  // Keep focus through resize. Refocusing would let the browser mask a clipped link.
  await last.focus()
  for (const [width, height] of sizes) {
    await fits(page, width, height)
    await expect(last).toBeFocused()
    await expect(last).toBeInViewport({ ratio: 0.99 })
    await expect(rail.getByRole('button', { name: /Switch project/ })).toBeInViewport({ ratio: 0.99 })
    await expect(projects).toBeInViewport({ ratio: 0.99 })
    await expect(rail.getByRole('button', { name: /^Local service v/ })).toBeInViewport({ ratio: 0.99 })
    expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)).toBeLessThanOrEqual(1)
  }
  await home.focus()
  for (const [width, height] of sizes) {
    await fits(page, width, height)
    await expect(home).toBeFocused()
    await expect(home).toBeInViewport({ ratio: 0.99 })
  }
  await page.goto(base + '/plugins/page-23')
  await expect(last).toHaveAttribute('aria-current', 'page')
  await expect(last).toBeInViewport({ ratio: 0.99 })
  await projects.focus()
  for (const height of [760, 759, 815, 608]) {
    await fits(page, 1280, height)
    await expect(last).toBeInViewport({ ratio: 0.99 })
    await expect(projects).toBeFocused()
    expect(await page.evaluate(() => scrollY)).toBe(0)
  }
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await home.click()
  await expect(page).toHaveURL(daemon.origin + base)
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await fits(page, 390, 844)
  await page.getByRole('button', { name: 'Project pages', exact: true }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByRole('button', { name: 'Enabled plugins' })).toHaveAttribute('aria-expanded', 'false')
  await drawer.getByRole('searchbox').fill('Plugin 24')
  await expect(drawer.getByRole('link', { name: 'Plugin 24' })).toBeVisible()
})

test('app navigation reaches the workspace and the full Projects catalog', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Protocol Project', slug: 'protocol-project', domain: 'protocol.test' })
  await page.goto('/projects/' + project.id)
  await page.getByRole('link', { name: 'StackOS overview' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Workspace overview' })).toBeVisible()
  await page.getByRole('main').getByRole('link', { name: 'Projects', exact: true }).click()
  await expect(page.getByRole('main').getByRole('link', { name: /Protocol Project/ })).toBeVisible()
  for (const [width, height] of screens) await fits(page, width, height)
  await accessible(page, 'Workspace to Projects')
})
