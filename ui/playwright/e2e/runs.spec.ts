import { expect, test } from '../helpers'
import { runs, scheduled } from '../scheduled'

test('filters loaded run history by status and request, then opens the matching details', async ({ page, daemon }) => {
  const project = await runs(page, daemon, id => [
    scheduled(id), { ...scheduled(id, 'aborted'), request_id: 23, task_key: 'workflow-41', run_plan_id: 41 },
  ])
  const table = page.getByRole('table', { name: 'Automation runs' })
  await expect(table.locator('tbody tr')).toHaveCount(2)
  await page.getByRole('combobox', { name: 'Filter run status' }).click()
  await page.getByRole('option', { name: 'Started' }).click()
  await expect(table.locator('tbody tr')).toHaveCount(1)
  await expect(table).toContainText('Request #24')
  await page.getByRole('searchbox', { name: 'Search runs' }).fill('#23')
  await expect(page.getByText('No matching runs in loaded history.')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(table.locator('tbody tr')).toHaveCount(2)
  await page.getByRole('button', { name: 'View run 23' }).click()
  const panel = page.getByRole('dialog', { name: 'Daily review' })
  await expect(panel).toContainText('Review the notes.')
  await expect(panel.getByRole('link', { name: 'View in Work' })).toHaveAttribute(
    'href', '/projects/' + project.id + '/tasks?view=graph&task=workflow-41')
  await expect(panel.getByRole('button', { name: /Run actions/ })).toHaveCount(0)
})

test('empty run history describes the first scheduled request', async ({ page, daemon }) => {
  await runs(page, daemon)
  await expect(page.getByText('No runs yet', { exact: true })).toBeVisible()
  await expect(page.getByText('The first scheduled request will appear here.')).toBeVisible()
})
