import { catalogReady, chooseService, manage, settings } from '../accounts'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, createProject, getAccountEditState, storeAccount } from '../helpers'

test.describe('Connections — reusable Account lifecycle', () => {
  test('attaches an existing Account and edits it from the project Connections surface', async ({ page, daemon }) => {
    const project = await createProject(daemon, {
      name: 'Connections Project',
      slug: 'connections-project',
      domain: 'connections.example.test',
    })
    const account = await storeAccount(daemon, {
      providerKey: 'ftp',
      authMethodKey: 'ftp-password',
      displayName: 'Production FTP',
      fields: {
        host: 'ftp.example.test',
        username: 'deploy',
        password: 'ftp-test-secret',
        tls_mode: 'none',
      },
    })

    await page.goto(`/projects/${project.id}/connections`)
    await expect(page.getByRole('heading', { level: 1, name: 'Connections' })).toBeVisible()
    await expect(page.getByText('No services connected')).toBeVisible()
    await page.getByRole('button', { name: 'Add connection' }).first().click()
    const attachPanel = page.getByRole('dialog', { name: 'Add connection' })
    await expect(attachPanel).toContainText('Production FTP')
    await attachPanel.getByRole('radio', { name: /Production FTP/ }).check()
    await attachPanel.getByRole('button', { name: 'Attach Account' }).click()

    const panel = await manage(page, 'Production FTP')
    await settings(panel)
    await expect(page).toHaveURL(`/projects/${project.id}/connections`)

    await page.getByLabel('Account name').fill('Updated FTP')
    await page.getByRole('button', { name: 'Save changes' }).click()

    await expect(page.getByText('Account updated.')).toBeVisible()
    await expect(page.getByRole('dialog', { name: 'Updated FTP' })).toBeVisible()

    const editState = await getAccountEditState(daemon, account.credentialRef)
    expect(editState.values.host).toBe('ftp.example.test')
    expect(editState.secret_present).toEqual({ password: true })
  })

  test('keeps Connections selected and reloads only the selected project data', async ({ page, daemon }) => {
    const alpha = await createProject(daemon, {
      name: 'Connections Alpha',
      slug: 'connections-alpha',
      domain: 'connections-alpha.example.test',
    })
    const beta = await createProject(daemon, {
      name: 'Connections Beta',
      slug: 'connections-beta',
      domain: 'connections-beta.example.test',
    })
    await storeAccount(daemon, {
      providerKey: 'ftp',
      authMethodKey: 'ftp-password',
      displayName: 'Alpha FTP',
      attachProjectId: alpha.id,
      fields: {
        host: 'alpha.example.test',
        username: 'deploy',
        password: 'alpha-test-secret',
        tls_mode: 'none',
      },
    })

    await page.goto(`/projects/${alpha.id}/connections?section=services`)
    await expect(page.getByRole('heading', { level: 1, name: 'Connections' })).toBeVisible()
    await expect(page.getByText('Alpha FTP', { exact: true })).toBeVisible()

    await page.getByRole('button', { name: 'Switch project' }).click()
    await page.getByRole('button', { name: /^Connections Beta/ }).click()

    await expect(page).toHaveURL(
      new RegExp(`/projects/${beta.id}/connections\\?section=services$`),
    )
    await expect(page.getByRole('heading', { level: 1, name: 'Connections' })).toBeVisible()
    await expect(page.getByText('No services connected')).toBeVisible()
    await expect(page.getByText('Alpha FTP', { exact: true })).toHaveCount(0)

    await page.getByRole('button', { name: 'Switch project' }).click()
    await page.getByRole('button', { name: /^Connections Alpha/ }).click()

    await expect(page).toHaveURL(
      new RegExp(`/projects/${alpha.id}/connections\\?section=services$`),
    )
    await expect(page.getByText('Alpha FTP', { exact: true })).toBeVisible()
  })

  test('renders manifest-driven OAuth readiness and setup guidance accessibly', async ({ page, daemon }) => {
    const project = await createProject(daemon, {
      name: 'OAuth Readiness Project',
      slug: 'oauth-readiness-project',
      domain: 'oauth-readiness.example.test',
    })
    await storeAccount(daemon, {
      providerKey: 'hubspot',
      authMethodKey: 'oauth2_authorization_code',
      displayName: 'HubSpot OAuth Draft',
      attachProjectId: project.id,
      fields: {
        client_id: 'e2e-client-id',
        client_secret: 'e2e-client-secret',
        scope_bundles: ['sales'],
      },
    })

    await page.goto(`/projects/${project.id}/connections`)
    await expect(page.getByRole('heading', { level: 1, name: 'Connections' })).toBeVisible()
    const connection = await manage(page, 'HubSpot OAuth Draft')
    await expect(connection.getByText('Capability readiness', { exact: true })).toBeVisible()
    for (const label of [
      'CRM Core',
      'Sales',
      'Marketing',
      'Bulk',
      'Webhooks',
      'Custom Workflow Automation',
      'Transactional Communications',
    ]) {
      await expect(connection.getByText(label, { exact: true })).toBeVisible()
    }

    const panel = connection
    await settings(panel)
    await expect(panel).toBeVisible()
    await panel.getByText('Setup and permissions', { exact: true }).click()
    await expect(
      panel.getByText('https://auth.stackos.flowmonkey.io/api/v1/auth/oauth/callback', {
        exact: true,
      }),
    ).toBeVisible()
    await expect(panel.getByRole('link', { name: /Provider console/ })).toHaveAttribute(
      'href',
      'https://app.hubspot.com/developer-projects',
    )
    await expect(panel.getByText('Reconnect guidance', { exact: true })).toBeVisible()
    await expect(panel.getByRole('button', { name: 'Reconnect' })).toBeVisible()
    await expect(page.locator('.ui-sidepanel__overlay')).toHaveCSS('opacity', '1')

    const axe = await new AxeBuilder({ page })
      .include('[role="dialog"]')
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze()
    expect(
      axe.violations,
      axe.violations.map((violation) => `${violation.id}: ${violation.help}`).join('\n'),
    ).toEqual([])
  })

  test('isolates keyboard-selected method drafts and clears them on discard and project change', async ({ page, daemon }) => {
    const writes: string[] = []
    page.on('request', request => {
      const path = new URL(request.url()).pathname
      if (request.method() !== 'GET' && /auth\/accounts|connections\/accounts/.test(path)) writes.push(path)
    })
    const project = await createProject(daemon, {
      name: 'Auth Method Choice Project',
      slug: 'auth-method-choice-project',
      domain: 'auth-method-choice.example.test',
    })

    await page.goto(`/projects/${project.id}/connections`)
    await page.getByRole('button', { name: 'Add connection' }).first().click()

    const attachPanel = page.getByRole('dialog', { name: 'Add connection' })
    await attachPanel.getByRole('button', { name: 'Create another Account' }).click()
    const panel = page.getByRole('dialog', { name: 'Add connection' })
    await expect(panel).toBeVisible()
    await chooseService(panel, 'hubspot', 'HubSpot')

    await expect(
      panel.getByText('Choose an authentication method to review its setup and continue.'),
    ).toBeVisible()
    await expect(panel.getByRole('button', { name: 'Save and verify' })).toBeDisabled()
    await expect(panel.getByLabel('OAuth Client ID')).toHaveCount(0)
    await expect(
      panel.getByRole('textbox', { name: 'Private App Access Token', exact: true }),
    ).toHaveCount(0)

    const oauth = panel.getByRole('radio', { name: /Connect with HubSpot/ })
    const privateApp = panel.getByRole('radio', { name: /Private app access token/ })
    await oauth.focus()
    await page.keyboard.press('Space')
    await expect(oauth).toBeChecked()
    const client = panel.getByLabel('OAuth Client ID')
    const token = panel.getByRole('textbox', { name: 'Private App Access Token', exact: true })
    const canary = 'synthetic-only-token'
    await client.fill('temporary-client')

    await oauth.focus()
    await page.keyboard.press('ArrowRight')
    await expect(privateApp).toBeChecked()
    await expect(panel.getByLabel('OAuth Client ID')).toHaveCount(0)
    await expect(
      panel.getByRole('textbox', { name: 'Private App Access Token', exact: true }),
    ).toBeVisible()

    await expect(token).toHaveValue('')
    await expect(token).toHaveAttribute('type', 'password')
    await token.fill(canary)
    await privateApp.focus()
    await page.keyboard.press('ArrowLeft')
    await expect(oauth).toBeChecked()
    await expect(client).toHaveValue('temporary-client')
    await expect(token).toHaveCount(0)

    const axe = await new AxeBuilder({ page })
      .include('[role="dialog"]')
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze()
    expect(
      axe.violations,
      axe.violations.map((violation) => `${violation.id}: ${violation.help}`).join('\n'),
    ).toEqual([])
    await privateApp.press('Space')
    await expect(token).toHaveValue(canary)
    await panel.locator('[data-back]').click()
    await chooseService(panel, 'ftp', 'FTP')
    await expect(panel.locator('input[type=password]').first()).toHaveValue('')
    await expect(panel.getByLabel('Account name')).not.toHaveValue('temporary-client')
    expect(await page.evaluate(value => JSON.stringify([localStorage, sessionStorage]).includes(value), canary)).toBe(false)
    expect((await page.content()).includes(canary)).toBe(false)
    await panel.getByRole('button', { name: 'Close panel' }).click()
    await page.getByRole('button', { name: 'Discard changes', exact: true }).click()
    await expect(panel).toBeHidden()

    async function checkEmpty() {
      await page.getByRole('button', { name: 'Add connection' }).first().click()
      await panel.getByRole('button', { name: 'Create another Account' }).click()
      await chooseService(panel, 'hubspot', 'HubSpot')
      await oauth.press('Space')
      await expect(client).toHaveValue('')
      await privateApp.press('Space')
      await expect(token).toHaveValue('')
    }
    await checkEmpty()
    await token.fill(canary)
    const other = await createProject(daemon, { name: 'Second', slug: 'second', domain: 'second.example.test' })
    await page.goto('/projects/' + other.id + '/connections')
    await expect(panel).toBeHidden()
    await checkEmpty()
    expect(await page.evaluate(value => JSON.stringify([localStorage, sessionStorage]).includes(value), canary)).toBe(false)
    expect(writes).toEqual([])
  })

  test('pins the saved method, keeps readiness secret-free, and revokes locally', async ({ page, daemon }) => {
    const secretCanary = 'hubspot-e2e-private-token-canary'
    const project = await createProject(daemon, {
      name: 'Auth Method Lifecycle Project',
      slug: 'auth-method-lifecycle-project',
      domain: 'auth-method-lifecycle.example.test',
    })
    await storeAccount(daemon, {
      providerKey: 'hubspot',
      authMethodKey: 'private_app_token',
      displayName: 'HubSpot Private App',
      attachProjectId: project.id,
      fields: {
        access_token: secretCanary,
      },
    })

    await page.goto(`/projects/${project.id}/connections`)
    const connection = await manage(page, 'HubSpot Private App')
    await expect(connection.getByText('Capability readiness', { exact: true })).toBeVisible()
    await expect(connection.getByText('Private app access token', { exact: true })).toBeVisible()
    expect((await page.content()).includes(secretCanary)).toBe(false)

    const panel = connection
    await settings(panel)
    await expect(panel.getByRole('radio')).toHaveCount(0)
    await expect(panel).toContainText(
      'Authentication method is locked to Private app access token.',
    )
    await expect(panel).toContainText('create and test another Account')
    await expect(panel).toContainText('Move each project and bot to the new Account before revoking this one.')
    expect((await page.content()).includes(secretCanary)).toBe(false)

    await expect(page.locator('.ui-sidepanel__overlay')).toHaveCSS('opacity', '1')
    const axe = await new AxeBuilder({ page })
      .include('[role="dialog"]')
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze()
    expect(
      axe.violations,
      axe.violations.map((violation) => `${violation.id}: ${violation.help}`).join('\n'),
    ).toEqual([])

    await panel.getByRole('button', { name: 'Back' }).click()
    await panel.getByText('Remove from this project').click()
    await panel.getByRole('button', { name: 'Detach', exact: true }).click()
    await page
      .getByRole('dialog', { name: 'Detach this Account?' })
      .getByRole('button', { name: 'Detach Account' })
      .click()
    await expect(page.getByText('No services connected')).toBeVisible()

    await page.goto('/accounts')
    const saved = await manage(page, 'HubSpot Private App')
    await saved.getByText('Remove account', { exact: true }).click()
    await saved.getByRole('button', { name: 'Revoke Account' }).click()
    await page
      .getByRole('dialog', { name: 'Revoke this Account?' })
      .getByRole('button', { name: 'Revoke Account' })
      .click()
    await expect(page.getByText('No Accounts yet')).toBeVisible()
    expect((await page.content()).includes(secretCanary)).toBe(false)
  })
})

test('keeps Add Account and Connection footer actions stationary across service selection and Back', async ({ page, daemon }) => {
  const project = await createProject(daemon, { name: 'Drawer', slug: 'drawer', domain: 'drawer.example.test' })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  for (const scoped of [false, true]) {
    await page.goto(scoped ? '/projects/' + project.id + '/connections' : '/accounts')
    const label = scoped ? 'Add connection' : 'Add Account'
    const panel = page.getByRole('dialog', { name: label, exact: true })
    for (const width of [320, 1000]) {
      await page.setViewportSize({ width, height: 710 })
      await page.getByRole('button', { name: label, exact: true }).first().click()
      if (scoped) await panel.getByRole('button', { name: 'Create another Account' }).click()
      const primary = panel.locator('button[form=account-credential-form]')
      const back = panel.locator('[data-back]')
      async function positions() {
        await expect(back).toBeInViewport({ ratio: 1 })
        await expect(primary).toBeInViewport({ ratio: 1 })
        return Promise.all([back.boundingBox(), primary.boundingBox()])
      }
      await catalogReady(panel)
      const original = await positions()
      await panel.locator('[data-service]').first().click()
      await expect(back).toHaveText('Back')
      expect(await positions()).toEqual(original)
      await back.click()
      await expect(primary).toHaveText('Save Account')
      await catalogReady(panel)
      expect(await positions()).toEqual(original)
      await panel.getByRole('button', { name: 'Close panel' }).click()
      await expect(panel).toBeHidden()
    }
  }
})
