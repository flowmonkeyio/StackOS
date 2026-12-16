import type { Page } from '@playwright/test'
import { createProject, expect, expectHttpError, test } from '../helpers'
import { consoleRoutes, visit } from '../routes'

async function expectCenteredLaunch(page: Page) {
  const offset = await page.locator('.console-launch__panel').evaluate(panel => {
    const rect = panel.getBoundingClientRect()
    return Math.abs(rect.left + rect.width / 2 - window.innerWidth / 2)
  })
  expect(offset).toBeLessThanOrEqual(1)
  // Overlay scrollbars can hide a reserved gutter in the geometry check.
  await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'auto')
}

test('walks the built app and project routes and returns from a workflow', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Console Project', slug: 'console-project', domain: 'console.example.com' })
  for (const route of consoleRoutes(project)) {
    await visit(page, route)
    await expect(page).toHaveURL(daemon.origin + route[0])
    if (route[0].endsWith('engineering.tracked-delivery')) {
      await page.getByRole('link', { name: /Back to Engineering/ }).click()
      await expect(page).toHaveURL(daemon.origin + '/projects/' + project.id + '/plugins/engineering')
    }
  }
})

test('announces each blocked startup phase and recovers to the requested screen', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 608 })
  let connect!: () => void
  const pendingAuth = new Promise<void>(resolve => { connect = resolve })
  let release!: () => void
  const pendingCatalog = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/v1/auth/ui-token', async route => {
    await pendingAuth
    await route.fallback()
  }, { times: 1 })
  const catalog = '/api/v1/projects'
  expectHttpError(page, catalog, 503)
  await page.route(url => url.pathname === catalog, async route => {
    await pendingCatalog
    await route.fulfill({ status: 503, json: { detail: 'Fixture outage' } })
  }, { times: 1 })
  await page.goto('/?view=projects', { waitUntil: 'domcontentloaded' })
  const icon = await page.locator('link[rel="icon"]').getAttribute('href')
  expect(icon).toMatch(/^\/assets\/stackos-icon-[\w-]+\.png$/)
  await expect(page.locator('.console-launch img')).toHaveAttribute('src', icon!)
  const status = page.getByRole('status')
  await expect(status).toHaveAccessibleName('Connecting to the local service…')
  await expectCenteredLaunch(page)
  await expect(page.getByRole('heading', { name: 'StackOS', exact: true })).toBeVisible()
  const stones = page.locator('.launch-mark .launch-stone:visible')
  await expect(stones).toHaveCount(5)
  // The native entrance has ended. The console only knows that a read is pending.
  await expect(stones.first()).toHaveCSS('animation-name', 'none')
  await expect(page.locator('.console-launch__progress')).toBeVisible()
  await expect(page.getByRole('progressbar')).toHaveCount(0)
  await page.locator('.console-launch img').dispatchEvent('error')
  await page.locator('script[type="module"][src]').dispatchEvent('error')
  await expect(status).toHaveAccessibleName('Connecting to the local service…')
  await expect(page.getByRole('button')).toHaveCount(0)
  connect()
  await expect(status).toHaveAccessibleName('Loading projects…')
  await expectCenteredLaunch(page)
  await expect(page.getByRole('button')).toHaveCount(0)
  release()
  await expect(page.getByRole('heading', { name: 'Could not load projects' })).toBeVisible()
  await expect(page.locator('#app img')).toHaveAttribute('src', icon!)
  await expect(page.locator('html')).toHaveCSS('scrollbar-gutter', 'stable')
  await expect(page.getByText('Fixture outage')).toHaveCount(0)
  await page.getByRole('button', { name: /Retry/ }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Projects' })).toBeVisible()
  await expect(page.locator('.brand-symbol')).toHaveAttribute('src', icon!)
  await expect(page.locator('.brand-symbol')).toHaveJSProperty('naturalWidth', 256)
  await expect(page.locator('#cs-main')).toHaveCSS('scrollbar-gutter', 'stable')
})

test('a failed entry recovers at the same deep link without mistaking a late icon error for launch failure', async ({ page, daemon }) => {
  await page.addInitScript(() => localStorage.setItem('cs:theme', new URLSearchParams(location.search).get('theme') ?? 'light'))
  for (const [theme, status] of [['light', 404], ['dark', 503]] as const) {
    const path = '/accounts?theme=' + theme + '#accounts'
    await page.route(/\/assets\/index-[\w-]+\.js$/, async route => {
      expectHttpError(page, new URL(route.request().url()).pathname, status)
      await route.fulfill({ status, contentType: 'application/javascript', body: 'Private failure details' })
    }, { times: 1 })
    await page.goto(path)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.getByRole('heading', { name: 'Could not load StackOS' })).toBeVisible()
    await expectCenteredLaunch(page)
    await expect(page.locator('.launch-mark')).toBeHidden()
    await expect(page.locator('.console-launch img')).toBeVisible()
    await expect(page.getByRole('alert')).toContainText('local service')
    await expect(page.getByText('Private failure details')).toHaveCount(0)
    await expect(page.locator('.console-launch__progress')).toHaveCount(0)
    await expect(page.getByRole('status')).toHaveCount(0)
    await page.keyboard.press('Tab')
    await expect(page.getByRole('button', { name: 'Retry' })).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('heading', { level: 1, name: 'Accounts', exact: true })).toBeVisible()
    await expect(page).toHaveURL(daemon.origin + path)
    await page.evaluate(() => {
      const icon = document.body.appendChild(new Image())
      icon.dispatchEvent(new Event('error'))
      icon.remove()
    })
    await expect(page.getByRole('heading', { level: 1, name: 'Accounts', exact: true })).toBeVisible()
    await expect(page.locator('.console-launch')).toHaveCount(0)
  }
})
