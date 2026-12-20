import type { Page } from '@playwright/test'

import { expect, expectHttpError } from './helpers'

export function consoleRoutes(project: { id: number; name: string }) {
  const home = '/projects/' + project.id
  return [
    ['/', 'Workspace overview'], ['/?view=projects', 'Projects'], ['/accounts', 'Accounts'],
    ['/setup', 'Backups'], ['/patterns', 'Patterns'], [home, project.name],
    [home + '/tasks', 'Work'], [home + '/schedules', 'Automations'],
    [home + '/cost-budget', 'Spend'], [home + '/agents', 'Agents'],
    [home + '/setup', 'Project setup'], [home + '/connections', 'Connections'],
    [home + '/library', 'Library'], [home + '/library?tab=notes', 'Library'],
    [home + '/plugins', 'Plugins'],
    [home + '/plugins/engineering', 'Engineering'],
    [home + '/plugins/engineering/workflows/engineering.tracked-delivery', 'Engineering Tracked Delivery'],
    [home + '/finance', 'Finance'],
  ] as const
}

export async function visit(page: Page, [path, name]: ReturnType<typeof consoleRoutes>[number]) {
  const finance = path.endsWith('/finance')
  if (finance) expectHttpError(page, '/api/v1/operations/finance.status/call', 403)
  await page.goto(path)
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
  await ready(page)
  if (finance) await expect(page.getByText('Set up Finance', { exact: true })).toBeVisible()
}

export async function ready(page: Page) {
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0)
  await expect.poll(() => page.locator('img').evaluateAll(images => images.every(image =>
    image instanceof HTMLImageElement && image.complete && image.naturalWidth > 0))).toBe(true)
}
