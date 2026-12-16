import { chooseService, settings } from '../accounts'
import { generateKeyPairSync } from 'node:crypto'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, getAccountEditState } from '../helpers'

// This fixture contains an ephemeral private key: do not capture request bodies in traces/video.
test.use({ trace: 'off', video: 'off' })

test('saves service-account JSON locally and edits delegation through the generic Account panel', async ({ page, daemon }) => {
  const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 })
  const keyJson = JSON.stringify({
    type: 'service_account', client_email: 'browser@example.iam.gserviceaccount.com',
    private_key: privateKey.export({ type: 'pkcs8', format: 'pem' }).toString(),
    token_uri: 'https://oauth2.googleapis.com/token',
  }, null, 2)
  const summary = 'Google service-account token acquired; resource access is unverified.'
  const nextAction = 'Verify access to the intended Google resource before relying on this Account.'
  let credentialRef = ''
  let testCalls = 0
  let oauthStarts = 0
  page.on('request', (request) => {
    if (request.url().endsWith('/start')) oauthStarts += 1
  })
  // Intercept the local daemon test route BEFORE Save. Intercepting Google in
  // the browser would not intercept server-side token acquisition.
  await page.route('**/api/v1/auth/accounts/*/test', async (route) => {
    testCalls += 1
    credentialRef = new URL(route.request().url()).pathname.split('/').at(-2)!
    await route.fulfill({ json: { data: {
      credential_ref: credentialRef, provider_key: 'google-workspace', ok: true,
      status: 'connected', summary, next_action: nextAction,
      checked_at: '2026-09-25T00:00:00Z', retryable: false,
      metadata: { verification: 'token_acquisition_only', resource_access: 'unverified' },
    } } })
  })
  await page.goto('/accounts')
  await page.getByRole('button', { name: 'Add Account' }).first().click()
  const panel = page.getByRole('dialog', { name: 'Add Account' })
  await chooseService(panel, 'google-workspace', 'Google Workspace')
  await expect(panel.getByRole('button', { name: 'Save and verify' })).toBeDisabled()
  const serviceAccount = panel.getByRole('radio', { name: /Service account/ })
  await serviceAccount.focus()
  await page.keyboard.press('Space')
  await expect(serviceAccount).toBeChecked()
  await panel.getByLabel('Account name').fill('Synthetic Workspace service account')
  const keyInput = panel.getByRole('textbox', { name: 'Service-account JSON key', exact: true })
  await expect(keyInput).toHaveAttribute('type', 'password')
  // Keep the synthetic key out of Playwright's action titles and logs.
  await keyInput.evaluate((input, value) => {
    if (!(input instanceof HTMLInputElement) || input.type !== 'password') throw new Error('Unmasked field')
    input.value = value
    input.dispatchEvent(new Event('input', { bubbles: true }))
  }, keyJson)
  await panel.getByLabel('Delegated Workspace user', { exact: true }).fill('operator@example.com')
  await panel.getByRole('button', { name: 'Save and verify' }).click()
  const saved = page.getByRole('dialog', { name: 'Synthetic Workspace service account' })
  await expect(saved.getByText(summary, { exact: false })).toBeVisible()
  await expect(saved.getByText(nextAction, { exact: false })).toBeVisible()
  expect(testCalls).toBe(1)
  expect(oauthStarts).toBe(0)
  expect((await page.content()).includes('BEGIN PRIVATE KEY')).toBe(false)
  let edit = await getAccountEditState(daemon, credentialRef)
  expect(edit.secret_present).toEqual({ service_account_json: true })
  expect(edit.values.delegated_subject).toBe('operator@example.com')

  await settings(saved)
  await expect(saved.getByRole('radio')).toHaveCount(0)
  await expect(saved).toContainText('Authentication method is locked to Service account')
  await expect(saved.getByRole('textbox', { name: 'Service-account JSON key', exact: true })).toHaveValue('')
  await expect(saved).toContainText('Saved — leave blank to keep it.')
  await saved.getByLabel('Delegated Workspace user', { exact: true }).fill('')
  const axe = await new AxeBuilder({ page }).include('[role="dialog"]')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  expect(axe.violations.map(({ id, help }) => ({ id, help }))).toEqual([])
  await saved.getByRole('button', { name: 'Save changes' }).click()
  await expect(saved.getByText('Account updated.')).toBeVisible()
  edit = await getAccountEditState(daemon, credentialRef)
  expect(edit.values.delegated_subject ?? '').toBe('')
  expect(edit.secret_present).toEqual({ service_account_json: true })
  expect(testCalls).toBe(1)
  expect(oauthStarts).toBe(0)
})
