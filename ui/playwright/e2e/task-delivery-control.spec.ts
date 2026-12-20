import type { Locator } from '@playwright/test'
import { createProject, expect, operation, test } from '../helpers'
import { TaskDeliveryStateOutAllowed_actions as Action, TaskDeliveryStateOutStatus as Status } from '../../src/api'
import type { TrackerSnapshot } from '../../src/lib/task-tracker/types'

for (const theme of ['light', 'dark'] as const) {
  test(`Work controls the same task from board, graph and details in ${theme} mode`, async ({ page, daemon }) => {
    const project = await createProject(daemon, { name: 'Task controls', slug: 'task-controls', domain: 'fixture.test' })
    const task = { project_id: project.id, task_key: 'compile' }
    const created = await operation<{ data: { task: { id: number } } }>(daemon, 'tracker.createTask', {
      project_id: project.id, key: task.task_key, title: 'Compile project', status: 'in-progress',
    })
    await operation(daemon, 'tracker.createTicket', { ...task, key: 'build', title: 'Compile sources', status: 'in-progress' })

    // Supply a synthetic handoff and receipts. Never launch an agent in a UI test.
    const transitions = [
      { status: Status.running, actions: [Action.pause, Action.take_over], operation: 'pauseDelivery' },
      { status: Status.paused, actions: [Action.take_over, Action.resume], operation: 'takeOverDelivery' },
      { status: Status.manual, actions: [Action.pause, Action.resume], operation: 'resumeDelivery' },
      // Delivery can finish before the readback, removing the menu that opened the dialog.
      theme === 'dark' ? { status: Status.complete, actions: [] } : { status: Status.queued, actions: [Action.pause, Action.take_over] },
    ]
    let releasePause!: () => void
    const pauseResponse = new Promise<void>(resolve => { releasePause = resolve })
    let step = 0
    const handoff = () => String(step + 1).repeat(32)
    const requests: string[] = []
    const url = (name: string) => `${daemon.origin}/api/v1/operations/tracker.${name}/call`
    await page.route(url('get'), async route => {
      const data = await operation<TrackerSnapshot>(daemon, 'tracker.get', route.request().postDataJSON().arguments)
      const row = data.tasks.find(t => t.key === task.task_key)
      const { status, actions } = transitions[step]!
      if (row) row.delivery = { status, allowed_actions: actions, handoff_id: handoff(), reason: null, ticketKey: null, stop_context: null }
      await route.fulfill({ json: data })
    })
    for (const { operation: name } of transitions) {
      if (!name) continue
      await page.route(url(name), async route => {
        const action = transitions[step]!
        expect(name).toBe(action.operation)
        const args = route.request().postDataJSON().arguments
        expect(args).toMatchObject({ ...task, expected_handoff_id: handoff(), expected_status: action.status,
          reason: expect.stringMatching(/\S/), idempotency_key: expect.any(String) })
        requests.push(args.idempotency_key)
        if (name === 'pauseDelivery') await pauseResponse
        step++
        await route.fulfill({ json: { data: { ...task, status: transitions[step]!.status, handoff_id: handoff() } } })
      })
    }

    await page.setViewportSize(theme === 'light' ? { width: 1280, height: 828 } : { width: 960, height: 608 })
    await page.emulateMedia({ colorScheme: theme })
    await page.goto(`/projects/${project.id}/tasks`)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    async function openAction(trigger: Locator, label: string) {
      await expect(trigger).toHaveAttribute('aria-haspopup', 'menu')
      await expect(trigger).toHaveAttribute('aria-expanded', 'false')
      if (theme === 'dark') await trigger.press('Enter')
      else await trigger.click()
      await expect(trigger).toHaveAttribute('aria-expanded', 'true')
      const menu = page.getByRole('menu')
      await expect(menu).toHaveAttribute('id', await trigger.getAttribute('aria-controls') ?? '')
      const item = page.getByRole('menuitem', { name: label, exact: true })
      await expect(item).toBeInViewport({ ratio: 1 })
      if (theme === 'dark') {
        await expect(menu).toBeFocused()
        await menu.press('Home')
        for (const name of await menu.getByRole('menuitem').allTextContents()) {
          if (name.trim() === label) break
          await menu.press('ArrowDown')
        }
        await menu.press('Enter')
      } else await item.click()
      const dialog = page.getByRole('dialog', { name: label + '?' })
      await expect(dialog).toContainText('Compile project')
      await expect(dialog).toHaveAccessibleDescription(new RegExp(`#${created.data.task.id}\\b`))
      await expect(dialog).toHaveAccessibleDescription(/Compile project/)
      return dialog
    }
    async function choose(trigger: Locator, label: string, consequence: RegExp) {
      const dialog = await openAction(trigger, label)
      await expect(dialog).toHaveAccessibleDescription(consequence)
      const button = dialog.getByRole('button', { name: label, exact: true })
      await expect(button).toBeInViewport({ ratio: 1 })
      if (theme === 'dark') await button.press('Enter')
      else await button.click()
      if (label === 'Pause delivery') {
        try {
          await expect(dialog.getByRole('status')).toHaveText(/pausing delivery/i)
          await expect(dialog.getByRole('button', { name: 'Close dialog' })).toHaveCount(0)
          await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled()
          await expect(dialog.locator('button[aria-busy=true]')).toBeDisabled()
          if (theme === 'dark') await page.keyboard.press('Escape')
          else await page.mouse.click(5, 5)
          await expect(dialog).toBeVisible()
        } finally {
          releasePause()
        }
      }
      await expect(dialog).toHaveCount(0)
      await expect(page.getByRole('dialog', { name: 'Check delivery status' })).toHaveCount(0)
    }
    const boardActions = page.getByRole('button', { name: 'Task actions for Compile project' })
    const cancelled = await openAction(boardActions, 'Pause delivery')
    if (theme === 'dark') await page.keyboard.press('Escape')
    else await cancelled.getByRole('button', { name: 'Cancel' }).click()
    await expect(cancelled).toHaveCount(0)
    await expect(boardActions).toBeFocused()
    expect(requests).toHaveLength(0)
    await choose(boardActions, 'Pause delivery', /progress/i)
    await expect(page.locator('.tracker-board__state')).toHaveText('Paused')
    await expect(boardActions).toBeFocused()
    await page.getByRole('tab', { name: 'Graph' }).click()
    const graphActions = page.getByRole('button', { name: 'Task actions', exact: true })
    await choose(graphActions, 'Take over', /terminal/i)
    await expect(page.getByRole('toolbar', { name: 'Work view controls' }).getByText('Manual control', { exact: true })).toBeVisible()
    await expect(graphActions).toBeFocused()
    await page.getByRole('button', { name: 'Task details', exact: true }).click()
    const detail = page.getByRole('dialog', { name: /Compile project/ })
    await expect(detail).toContainText('Manual control')
    await page.setViewportSize({ width: theme === 'light' ? 390 : 320, height: 720 })
    const detailActions = detail.getByRole('button', { name: 'Task actions' })
    await choose(detailActions, 'Resume delivery', /terminal/i)
    await expect(detail).toContainText('Automated')
    await expect(detail).not.toContainText('Manual control')
    if (theme === 'dark') {
      await expect(detailActions).toHaveCount(0)
      await expect(detail.getByRole('heading', { name: 'Compile project', exact: true })).toBeFocused()
    } else await expect(detailActions).toBeFocused()
    expect(requests).toHaveLength(3)
    expect(new Set(requests).size).toBe(3)
  })
}
