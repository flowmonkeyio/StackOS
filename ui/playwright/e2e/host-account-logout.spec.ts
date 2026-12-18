import { createProject, expect, expectHttpError, test } from '../helpers'

test('removing a saved Codex login keeps the current account on Home after a reload', async ({ page, daemon }) => {
  await createProject(daemon, { name: 'Personal', slug: 'personal', domain: 'personal.example.org' })
  const accounts = Array.from({ length: 6 }, (_, i) => ({
    email: 'account-' + i + '@example.org', account_ref: crypto.randomUUID(), identity_status: 'verified',
  }))
  const active = accounts[4]!
  const inactive = accounts[1]!
  const host = { accounts, desired: { account_ref: active.account_ref as string | null, revision: 7 }, pending_enrollment: null }
  const writes: unknown[] = []
  await page.route('**/operations/hostMcp.status/call', route => route.fulfill({
    json: { items: [{ host_key: 'codex', available: true, ok: true, connection_state: 'connected', status_label: 'Connected' }] },
  }))
  await page.route('**/operations/hostMcp.listAccounts/call', route => route.fulfill({ json: { hosts: { codex: host } } }))
  await page.route('**/operations/hostMcp.adoptAccount/call', route => route.fulfill({
    status: 422, json: { detail: 'Use Add account', data: { code: 'native_account_removed' } },
  }))
  await page.route('**/operations/hostMcp.removeAccount/call', route => {
    const args = route.request().postDataJSON().arguments
    writes.push(args)
    host.accounts = host.accounts.filter(row => row.account_ref !== args.account_ref)
    if (args.account_ref === host.desired.account_ref) host.desired = { account_ref: null, revision: 8 }
    return route.fulfill({ json: { data: host } })
  })

  await page.goto('/')
  const picker = page.getByRole('button', { name: 'Codex account: ' + active.email })
  const remove = (email: string) => page.getByRole('menuitem', { name: 'Remove ' + email + ' from Codex', exact: true })
  const dialog = page.getByRole('dialog', { name: 'Remove account' })
  const confirm = dialog.getByRole('button', { name: 'Remove account', exact: true })
  await picker.click()
  await expect(page.getByRole('menuitem', { name: /^Remove / })).toHaveCount(6)
  await expect(remove(active.email).locator('svg')).toBeVisible()
  await remove(active.email).click()
  await expect(dialog).toContainText(active.email)
  await expect(dialog.getByRole('checkbox')).not.toBeChecked()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
  expect(writes).toHaveLength(0)
  await picker.click()
  await remove(inactive.email).click()
  await expect(dialog).toContainText(inactive.email)
  await expect(dialog.getByRole('checkbox')).toHaveCount(0)
  await expect(dialog).toContainText('stays signed in')
  await confirm.click()
  await expect(dialog).toBeHidden()
  expect(writes).toEqual([{
    host_key: 'codex', account_ref: inactive.account_ref, expected_revision: 7, expected_current: false, sign_out_native: false, response_mode: 'raw',
  }])
  await page.reload()
  await picker.click()
  await expect(page.getByRole('menuitem', { name: inactive.email })).toHaveCount(0)
  await expect(page.getByRole('menuitem', { name: /Current/ })).toContainText(active.email)
  await expect(page.getByRole('menuitem', { name: 'Add account' })).toBeVisible()
  await remove(active.email).click()
  await expect(dialog.getByRole('checkbox')).not.toBeChecked()
  await confirm.click()
  await expect(dialog).toBeHidden()
  expect(writes[1]).toMatchObject({ account_ref: active.account_ref, expected_current: true, sign_out_native: false })
  expectHttpError(page, '/api/v1/operations/hostMcp.adoptAccount/call', 422)
  await page.reload()
  await page.getByRole('button', { name: 'Codex account: Choose account' }).click()
  await expect(remove(active.email)).toHaveCount(0)
  await expect(page.getByRole('menuitem', { name: /^Remove / })).toHaveCount(4)
  expect(writes).toHaveLength(2)
})
