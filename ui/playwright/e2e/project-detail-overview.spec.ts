import type { Page } from '@playwright/test'
import { ready } from '../routes'
import { createProject, expect, operation, test, type Daemon } from '../helpers'

async function expectFullWidthTasks(page: Page) {
  const tasks = page.getByRole('region', { name: 'Active tasks' })
  await expect(tasks).toBeVisible()
  const grid = await page.locator('.dash-sections').boundingBox()
  const bounds = await tasks.boundingBox()
  expect(bounds!.x).toBeCloseTo(grid!.x, 0)
  expect(bounds!.width).toBeCloseTo(grid!.width, 0)
  await expect(page.getByRole('region', { name: 'System status' })).toHaveCount(0)
}

test('opens actual status-filtered tickets without implying live agents', async ({ page, daemon }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  const project = await createProject(daemon, { name: 'Work Project', slug: 'work-project', domain: 'work.example.com' })
  await seedTickets(daemon, project.id)
  await page.goto('/projects/' + project.id)
  await expect(page.getByRole('heading', { level: 1, name: project.name })).toBeVisible()
  for (const name of ['Active tasks', 'Agent activity', 'Connected tools']) {
    await expect(page.getByRole('region', { name })).toBeVisible()
  }
  await expect(page.getByText(/Agents are working|Agents at work|Latest action calls/)).toHaveCount(0)
  await ready(page)
  await expectFullWidthTasks(page)
  await page.goto('/?view=projects')
  const count = page.getByRole('link', { name: 'In Progress 1 · Work Project tickets' })
  await expect(count).toHaveAttribute('href', '/projects/' + project.id + '/tasks?work_entry=tickets%3Ain-progress')
  await count.click()
  await expect(page.getByRole('tab', { name: 'Board', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('button', { name: 'Edit Contains tickets: In Progress' })).toBeVisible()
  const matchingTask = page.getByRole('button', { name: 'Task actions for Fixture work' })
  await expect(matchingTask).toBeVisible()
  await expect(page.getByRole('button', { name: 'Task actions for Completed-only fixture work' })).toHaveCount(0)
  await matchingTask.click()
  await page.getByRole('menuitem', { name: 'Task details' }).click()
  await page.getByRole('dialog').getByRole('button', { name: /Active fixture ticket/ }).click()
  await expect(page.getByRole('dialog', { name: /Active fixture ticket/ })).toBeVisible()
  expect(new URL(page.url()).searchParams.get('ticket')).toBe('fixture-active')
})

test('filters the directory and shows local service controls without granting desktop actions', async ({ page, daemon }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  const project = await createProject(daemon, { name: 'Directory Project', slug: 'directory-project', domain: 'directory.example.com' })
  await createProject(daemon, { name: 'Another Project', slug: 'another-project', domain: 'another.example.com' })
  await seedTickets(daemon, project.id)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'AI tool connections' })).toBeVisible()
  await expectFullWidthTasks(page)
  const trigger = page.getByRole('button', { name: /^Local service v/ })
  await expect(trigger).toHaveAccessibleDescription('Running')
  await expect(trigger).toHaveAccessibleName('Local service ' + await trigger.locator('.truncate').innerText())
  await trigger.press('Enter')
  const service = page.getByRole('dialog', { name: 'Local service' })
  await expect(service.getByRole('button', { name: 'Refresh', exact: true })).toBeEnabled()
  for (const name of ['Restart', 'Run doctor', 'Install or repair']) {
    await expect(service.getByRole('button', { name, exact: true })).toBeVisible()
    await expect(service.getByRole('button', { name, exact: true })).toBeDisabled()
  }
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await page.getByRole('main').getByRole('link', { name: 'Projects', exact: true }).click()
  const link = page.getByTitle('Open Directory Project Home')
  const other = page.getByTitle('Open Another Project Home')
  await expect(other).toBeVisible()
  await page.getByRole('combobox', { name: 'Ticket status' }).click()
  await page.getByRole('option', { name: 'In Progress' }).click()
  await expect(link).toBeVisible()
  await expect(other).toHaveCount(0)
  await page.getByRole('button', { name: 'Clear filters', exact: true }).click()
  await expect(other).toBeVisible()
  await page.getByRole('searchbox', { name: 'Search projects' }).fill('Directory')
  await expect(other).toHaveCount(0)
  await link.click()
  await expect(page).toHaveURL(daemon.origin + '/projects/' + project.id)
})

async function seedTickets(daemon: Daemon, projectId: number): Promise<void> {
  for (const [name, args] of [
    ['tracker.createTask', { project_id: projectId, key: 'fixture-work', title: 'Fixture work' }],
    ['tracker.createTicket', { project_id: projectId, task_key: 'fixture-work', key: 'fixture-active', title: 'Active fixture ticket', status: 'in-progress' }],
    ['tracker.createTicket', { project_id: projectId, task_key: 'fixture-work', key: 'fixture-complete', title: 'Completed fixture ticket', status: 'complete' }],
    ['tracker.createTask', { project_id: projectId, key: 'fixture-completed-only', title: 'Completed-only fixture work' }],
    ['tracker.createTicket', { project_id: projectId, task_key: 'fixture-completed-only', key: 'fixture-completed-only-ticket', title: 'Completed-only fixture ticket', status: 'complete' }],
  ] as const) {
    await operation(daemon, name, args)
  }
}
