import { expect, expectHttpError, test } from '../helpers'
import { runs, scheduled } from '../scheduled'

// The console no longer exposes the Action Calls route. Check confirmation,
// receipt handling and retry on the shared run action in Automations.
// Every abort is local to this fixture. No run is actually created or stopped.
for (const inspector of [false, true]) {
  test('confirms and retries an unconfirmed stop from the ' + (inspector ? 'inspector' : 'table'), async ({ page, daemon }) => {
    await page.setViewportSize({ width: inspector ? 390 : 960, height: 805 })
    const controls: object[] = []
    const order: string[] = []
    const path = '/api/v1/operations/runPlan.abort/call'
    expectHttpError(page, path, 409)
    await page.route(url => url.pathname === path, async route => {
      controls.push(route.request().postDataJSON().arguments)
      order.push('abort')
      if (controls.length === 1) {
        await route.fulfill({ status: 409, json: {
          detail: 'Run aborted, but managed process termination could not be confirmed.',
          data: { run_plan_id: 42, status: 'aborted', cancellation: { status: 'stop_unconfirmed' } },
        } })
      } else {
        await route.fulfill({ json: { data: {
          id: 42, project_id: project.id, status: 'aborted', cancellation: { status: 'managed_stopped' },
        } } })
      }
    })
    const project = await runs(page, daemon, id => {
      if (controls.length) order.push('read')
      return [scheduled(id, controls.length ? 'aborted' : 'started')]
    })
    const view = page.getByRole('button', { name: 'View run 24' })
    if (inspector) await view.click()
    const owner = inspector ? page.getByRole('dialog', { name: 'Daily review' }) : page.getByRole('main')
    const trigger = owner.getByRole('button', { name: /Run actions/ })
    await trigger.focus()
    await trigger.press('Enter')
    await page.getByRole('menuitem', { name: 'Abort run' }).click()
    const dialog = page.getByRole('dialog', { name: /Abort run\?|Run aborted/ })
    const abort = dialog.getByRole('button', { name: 'Abort run', exact: true })
    await expect(abort).toBeInViewport({ ratio: 1 })
    expect(controls).toHaveLength(0)
    await abort.press('Enter')
    await expect(dialog.getByText('Stop not confirmed')).toBeVisible()
    const retry = dialog.getByRole('button', { name: 'Retry abort' })
    await expect(retry).toBeEnabled()
    expect(order).toEqual(['abort', 'read'])
    await retry.press('Enter')
    await expect(dialog).toContainText('StackOS-owned automated work stopped.')
    expect(order).toEqual(['abort', 'read', 'read', 'abort', 'read'])
    for (const args of controls) expect(args).toMatchObject({
      project_id: project.id, run_plan_id: 42, actor: 'local-console', reason: 'Aborted by operator from the local console.',
    })
    await dialog.getByRole('button', { name: 'Done' }).press('Enter')
    await expect(inspector ? owner.getByRole('button', { name: 'Close', exact: true }).last() : view).toBeFocused()
    await expect(owner).toContainText('Aborted')
    await expect(trigger).toHaveCount(0)
  })
}
