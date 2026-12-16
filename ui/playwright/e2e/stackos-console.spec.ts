import { createProject, expect, expectHttpError, test } from '../helpers'
import { consoleRoutes, visit } from '../routes'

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
  const status = page.getByRole('status')
  await expect(status).toHaveAccessibleName('Connecting to the local service…')
  await page.locator('.console-launch img').dispatchEvent('error')
  await page.locator('script[type="module"][src]').dispatchEvent('error')
  await expect(status).toHaveAccessibleName('Connecting to the local service…')
  await expect(page.getByRole('button')).toHaveCount(0)
  connect()
  await expect(status).toHaveAccessibleName('Loading projects…')
  await expect(page.getByRole('button')).toHaveCount(0)
  release()
  await expect(page.getByRole('heading', { name: 'Could not load projects' })).toBeVisible()
  await expect(page.getByText('Fixture outage')).toHaveCount(0)
  await page.getByRole('button', { name: /Retry/ }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Projects' })).toBeVisible()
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
