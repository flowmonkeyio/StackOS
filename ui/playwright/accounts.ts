import type { Locator, Page } from '@playwright/test'
import { expect } from './helpers'

export async function catalogReady(panel: Locator) {
  await expect(panel.locator('[data-service]').first()).toBeVisible()
  await expect.poll(() => panel.locator('img').evaluateAll(images => images.every(image =>
    image instanceof HTMLImageElement && image.complete && image.naturalWidth > 0))).toBe(true)
}

export async function chooseService(panel: Locator, key: string, label: string) {
  await catalogReady(panel)
  await panel.getByRole('searchbox', { name: 'Find a service or method' }).fill(label)
  const service = panel.locator('[data-service="' + key + '"]')
  await expect(service).toContainText(label)
  await service.press('Enter')
}

export async function manage(page: Page, name: string) {
  await page.getByRole('button', { name: 'Manage ' + name, exact: true }).click()
  const panel = page.getByRole('dialog', { name, exact: true })
  await expect(panel.getByText('Account overview')).toBeVisible()
  return panel
}

export async function settings(panel: Locator) {
  await panel.locator('[data-edit-account]').click()
  await expect(panel.getByText('Connection settings', { exact: true })).toBeVisible()
}
