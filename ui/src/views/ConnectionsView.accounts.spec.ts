import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import ConnectionsView from './ConnectionsView.vue'
import {
  apiKeyMethod,
  authConnection,
  authProvider,
  catalogJson,
  clickButton,
  json,
  mountConnections,
} from './connections/connectionsViewTestSupport'

const ORIG_FETCH = globalThis.fetch

const telegramUserMethod = [
  {
    key: 'tdlib-user-session',
    label: 'User account',
    auth_type: 'tdlib-user-session',
    description: '',
    interactive: false,
    payload_format: 'json',
    payload_field: null,
    fields: [],
    config: { native_authorization: true, account_kind: 'user' },
  },
]

describe('ConnectionsView reusable Accounts', () => {
  beforeEach(() => setActivePinia(createPinia()))

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('groups project accounts once per service and combines verification filters with search', async () => {
    const providers = [
      authProvider('firecrawl', 'Firecrawl', 'api-key', apiKeyMethod(), { connection_category: 'Research' }),
      authProvider('linear', 'Linear', 'api-key', apiKeyMethod(), { connection_category: 'Planning' }),
    ]
    const checked = '2026-09-05T00:00:00Z'
    const expires = '2027-09-05T00:00:00Z'
    const accounts = [
      authConnection({
        revokedAt: null, credentialRef: 'needs_setup', label: 'Index A', setupRequired: true,
        account: { display_name: 'Team search' }, expiresAt: expires,
      }),
      {
        ...authConnection({ revokedAt: null, credentialRef: 'verified', label: 'Index B' }),
        last_test: { ok: true, checked_at: checked, summary: 'Verified' },
      },
      authConnection({
        revokedAt: null, providerKey: 'linear', credentialRef: 'other', label: 'Backlog', lastTestedAt: checked,
      }),
      authConnection({ revokedAt: checked, label: 'Removed' }),
    ]
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts' || url === '/api/v1/projects/1/connections/accounts')
        return json({ project_id: 1, providers, accounts })
      return catalogJson(url) ?? json({})
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    const wrapper = mountConnections(router, document.body)
    await vi.waitFor(() => expect(wrapper.find('[aria-label="Manage Index A"]').exists()).toBe(true))
    const services = wrapper.get('section[aria-label="Services"]')
    const titles = () => services.findAll('.account-name').map(node => node.text())
    const group = services.get('section[aria-label="Firecrawl"]')
    expect(group.findAll('.provider-mark')).toHaveLength(1)
    expect(group.findAll('button[aria-label="Add Firecrawl connection"]')).toHaveLength(1)
    expect(group.get('h3').attributes('aria-label')).toBe('Firecrawl')
    expect(group.get('button[role=combobox] .service-title').text()).toBe('Firecrawl')
    expect(group.text()).toContain('Research')
    expect(titles()).toEqual(['Index A', 'Backlog'])
    const first = group.get('.account-row')
    expect(first.get('.identity').text()).toContain('Team search')
    expect(first.get('.identity').text()).toContain('API key')
    expect(first.get('.status').text()).toContain('Setup needed')
    expect(first.get('time').attributes('datetime')).toBe(expires)
    await group.get('button[role="combobox"]').trigger('click')
    const options = group.findAll('[role=option]')
    expect(options).toHaveLength(2)
    expect(options[0]!.text()).toContain('Index A')
    expect(options[1]!.text()).toContain('Index B')
    await options[1]!.trigger('click')
    expect(titles()).toEqual(['Index B', 'Backlog'])
    expect(group.get('.check-result time').attributes('datetime')).toBe(checked)
    expect(services.text()).not.toContain('No test yet')
    expect(services.find('button[aria-label^="Test "]').exists()).toBe(false)
    expect(services.get('[aria-label="Untested · Backlog"]').text()).toBe('Untested')
    const filters = services.get('[aria-label="Connection status filters"]')
    const choices = () => filters.findAll('button').map(node => node.text().replace(/\s/g, ''))
    expect(wrapper.get('#cs-subnav-services').text()).toMatch(/^Services\s*2$/)
    expect(choices()).toEqual(['Allaccounts3', 'Untested2', 'Needsattention1'])
    await filters.findAll('button')[1]!.trigger('click')
    expect(filters.get('[aria-pressed="true"]').text()).toContain('Untested')
    expect(titles()).toEqual(['Index A', 'Backlog'])
    const search = services.get('input[type="search"]')
    await search.setValue('planning')
    expect(titles()).toEqual(['Backlog'])
    expect(choices()).toEqual(['Allaccounts1', 'Untested1', 'Needsattention0'])
    expect(wrapper.get('#cs-subnav-services').text()).toMatch(/^Services\s*2$/)
    const attention = filters.findAll('button')[2]!
    attention.element.focus()
    await attention.trigger('click')
    expect(services.text()).toContain('No services match')
    expect(document.activeElement).toBe(attention.element)
    const clear = services.findAll('button').find(button => button.text() === 'Clear filters')!
    clear.element.focus()
    await clear.trigger('click')
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Find a service or account')
    expect(titles()).toEqual(['Index B', 'Backlog'])
    await search.setValue('Team search')
    expect(titles()).toEqual(['Index A'])
    await search.setValue('firecrawl')
    expect(titles()).toEqual(['Index B'])
    expect(services.get('section[aria-label="Firecrawl"] button[role="combobox"]').text()).toContain('2 accounts')
    await filters.findAll('button')[2]!.trigger('click')
    expect(titles()).toEqual(['Index A'])
    await services.get('[aria-label="Untested · Index A"]').trigger('click')
    expect(wrapper.text()).toContain('Account overview')
    wrapper.unmount()
  })

  it('shows a saved Telegram authorization as disconnected without a setup-warning row', async () => {
    const provider = authProvider('telegram', 'Telegram', 'tdlib', telegramUserMethod)
    const account = authConnection({
      revokedAt: null,
      status: 'disconnected',
      setupRequired: false,
      providerKey: 'telegram',
      credentialRef: 'cred_project_telegram',
      authType: 'tdlib-user-session',
      authMethodKey: 'tdlib-user-session',
      label: 'Telegram - Default',
      account: { provider_account_id: '123456', display_name: '@operator' },
    })
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts' || url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [provider], accounts: [account] })
      }
      return json({})
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections?section=services')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Telegram - Default'))
    const row = wrapper.get('ul[aria-label="Telegram connections"] > li')
    expect(row.classes()).not.toContain('bg-warning-subtle')
    expect(row.text()).toContain('Disconnected')
    expect(row.text()).not.toContain('Verification failed')
  })

  it('uses the same Telegram setup drawer from a project and resumes its challenge without connecting the session', async () => {
    const provider = authProvider('telegram', 'Telegram', 'tdlib', telegramUserMethod)
    const account = authConnection({
      revokedAt: null,
      status: 'pending',
      providerKey: 'telegram',
      credentialRef: 'cred_project_telegram',
      authType: 'tdlib-user-session',
      authMethodKey: 'tdlib-user-session',
      label: 'Telegram - Default',
    })
    const writes: Array<{ url: string; body: Record<string, unknown> | null }> = []
    let created = false
    const authorization = {
      credential_ref: 'cred_project_telegram',
      provider_key: 'telegram',
      status: 'challenge',
      generation: 4,
      challenge: {
        generation: 4,
        kind: 'phone_number',
        fields: ['phone_number'],
        metadata: {},
      },
    }

    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null
      if (init?.method === 'POST') writes.push({ url, body })
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/operations/account.application.status/call') {
        return json({ configured: true })
      }
      if (url === '/api/v1/auth/accounts' || url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: url.includes('/projects/1/') ? 1 : null,
          provider_key: null,
          providers: [provider],
          accounts: created ? [account] : [],
        })
      }
      if (url === '/api/v1/auth/accounts/telegram') {
        created = true
        return json({ data: account }, 201)
      }
      if (url === '/api/v1/auth/accounts/telegram/start') return json({ data: authorization })
      if (url === '/api/v1/auth/accounts/cred_project_telegram/authorization') {
        return json(authorization)
      }
      if (url === '/api/v1/auth/accounts/cred_project_telegram') {
        return json({ account, values: {}, secret_present: {} })
      }
      if (url === '/api/v1/projects/1/connections/accounts/cred_project_telegram/session') {
        return json({
          credential_ref: 'cred_project_telegram',
          provider_key: 'telegram',
          status: 'disconnected',
          connected: false,
          desired_connected: false,
          affects_other_projects: false,
          next_action: null,
        })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('No services connected'))
    await clickButton(wrapper, 'Add connection')
    await clickButton(wrapper, 'Create another Account')
    await vi.waitFor(() => expect(wrapper.text()).toContain('Account details'))
    await vi.waitFor(() => expect(wrapper.find('button[form="account-credential-form"]').attributes('disabled')).toBeUndefined())
    expect(wrapper.find('#connection-field-api_id').exists()).toBe(false)
    expect(wrapper.find('#connection-field-api_hash').exists()).toBe(false)
    await clickButton(wrapper, 'Save and continue')

    await vi.waitFor(() => expect(wrapper.text()).toContain('Enter your phone number'))
    expect(writes.filter(({ url }) => url === '/api/v1/auth/accounts/telegram')).toEqual([
      {
        url: '/api/v1/auth/accounts/telegram',
        body: {
          auth_method_key: 'tdlib-user-session',
          display_name: 'Telegram - Default',
          fields: {},
          attach_project_id: 1,
        },
      },
    ])
    expect(writes.find(({ url }) => url === '/api/v1/auth/accounts/telegram/start')?.body)
      .toMatchObject({
        credential_ref: 'cred_project_telegram',
        authorization_mode: 'phone',
        attach_project_id: 1,
        return_surface: 'project-connections',
      })
    expect(writes.some(({ url }) => url.endsWith('/session/connect'))).toBe(false)

    await clickButton(wrapper, 'Close')
    await clickButton(wrapper, 'Manage')
    await clickButton(wrapper, 'Sign in')
    await vi.waitFor(() => expect(wrapper.text()).toContain('Enter your phone number'))
    expect(writes.filter(({ url }) => url === '/api/v1/auth/accounts/telegram')).toHaveLength(1)
    expect(writes.filter(({ url }) => url === '/api/v1/auth/accounts/telegram/start')).toHaveLength(1)
    expect(writes.some(({ url }) => url.endsWith('/session/connect'))).toBe(false)
  })

  it('attaches a second Account from the same provider without duplicating the first', async () => {
    let attached = false
    const provider = authProvider('cloudflare-dns', 'Cloudflare DNS', 'api-key', apiKeyMethod())
    const first = authConnection({
      revokedAt: null,
      providerKey: 'cloudflare-dns',
      credentialRef: 'cred_cf_source',
      label: 'Cloudflare DNS - Source',
    })
    const second = {
      ...authConnection({
        revokedAt: null,
        providerKey: 'cloudflare-dns',
        credentialRef: 'cred_cf_target',
        label: 'Cloudflare DNS - Target',
      }),
      project_ids: [],
    }
    const pending = {
      ...authConnection({
        revokedAt: null,
        status: 'pending',
        providerKey: 'cloudflare-dns',
        credentialRef: 'cred_cf_pending',
        label: 'Cloudflare DNS - Pending',
      }),
      project_ids: [],
    }
    const staleRevoked = {
      ...authConnection({
        // Defend against old or partially migrated rows where only the status
        // represents revocation.
        revokedAt: null,
        status: 'revoked',
        providerKey: 'cloudflare-dns',
        credentialRef: 'cred_cf_revoked',
        label: 'Cloudflare DNS - Revoked',
      }),
      project_ids: [],
    }

    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: [
            first,
            { ...second, project_ids: attached ? [1] : [] },
            pending,
            staleRevoked,
          ],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: attached ? [first, { ...second, project_ids: [1] }] : [first],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts/cred_cf_target') {
        expect(init?.method).toBe('POST')
        expect(init?.body).toBeUndefined()
        attached = true
        return json({ data: { ...second, project_ids: [1] } })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:id/connections', component: ConnectionsView },
        { path: '/accounts', component: { template: '<div />' } },
      ],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Cloudflare DNS - Source'))
    const providerGroup = wrapper.find('section[aria-label="Cloudflare DNS"]')
    const addProviderConnection = providerGroup
      .findAll('button')
      .find((candidate) => candidate.attributes('aria-label') === 'Add Cloudflare DNS connection')
    expect(addProviderConnection).toBeDefined()
    await addProviderConnection?.trigger('click')

    expect(wrapper.text()).toContain('Accounts not yet attached')
    const optionLabels = () => wrapper.findAll('[role="radiogroup"] label')
      .map(option => option.get('.text-sm').text())
    expect(optionLabels()).toContain('Cloudflare DNS - Target')
    expect(optionLabels()).toContain('Cloudflare DNS - Pending')
    expect(optionLabels()).not.toContain('Cloudflare DNS - Source')
    expect(optionLabels()).not.toContain('Cloudflare DNS - Revoked')
    expect(optionLabels().every((label) => !label.includes(' · '))).toBe(true)

    await wrapper.find<HTMLInputElement>('input[aria-label="Find an account"]').setValue('pending')
    expect(optionLabels()).toEqual(['Cloudflare DNS - Pending'])
    await wrapper.find<HTMLInputElement>('input[aria-label="Find an account"]').setValue('target')
    expect(optionLabels()).toEqual(['Cloudflare DNS - Target'])
    await wrapper.get<HTMLInputElement>('input[type="radio"][name="available-account"]').setValue()
    await clickButton(wrapper, 'Attach Account')
    const updatedProviderGroup = () => wrapper.get('section[aria-label="Cloudflare DNS"]')
    await vi.waitFor(() => expect(updatedProviderGroup().get('.account-name').text()).toBe('Cloudflare DNS - Target'))
    expect(updatedProviderGroup().text()).toContain('Account attached to this project.')
    await updatedProviderGroup().get('[role="combobox"]').trigger('click')
    const choices = updatedProviderGroup().findAll('[role="option"]')
    expect(choices).toHaveLength(2)
    expect(choices[0]!.text()).toContain('Cloudflare DNS - Source')
    expect(choices[1]!.text()).toContain('Cloudflare DNS - Target')
    await choices[0]!.trigger('click')
    expect(updatedProviderGroup().get('.account-name').text()).toBe('Cloudflare DNS - Source')
    expect(updatedProviderGroup().text()).not.toContain('Account attached to this project.')
  })

  it('requires confirmation to detach a Connection and keeps the Account globally reusable', async () => {
    let attached = true
    let detachCalls = 0
    const provider = authProvider('cloudflare-dns', 'Cloudflare DNS', 'api-key', apiKeyMethod())
    const account = authConnection({
      revokedAt: null,
      providerKey: 'cloudflare-dns',
      credentialRef: 'cred_cf_reusable',
      label: 'Cloudflare DNS - Reusable',
    })

    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: [{ ...account, project_ids: attached ? [1] : [] }],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: attached ? [{ ...account, project_ids: [1] }] : [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts/cred_cf_reusable') {
        expect(init?.method).toBe('DELETE')
        detachCalls += 1
        attached = false
        return json({ data: { ...account, project_ids: [] } })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:id/connections', component: ConnectionsView },
        { path: '/accounts', component: { template: '<div />' } },
      ],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Cloudflare DNS - Reusable'))
    await clickButton(wrapper, 'Manage')
    await wrapper.get('[role="dialog"] summary').trigger('click')
    await clickButton(wrapper, 'Detach')
    expect(wrapper.text()).toContain('The Account remains available elsewhere.')
    await clickButton(wrapper, 'Keep attached')
    expect(detachCalls).toBe(0)
    expect(wrapper.text()).toContain('Cloudflare DNS - Reusable')

    await clickButton(wrapper, 'Detach')
    await clickButton(wrapper, 'Detach Account')
    await vi.waitFor(() => expect(detachCalls).toBe(1))
    await vi.waitFor(() => {
      expect(wrapper.text()).not.toContain('Cloudflare DNS - Reusable')
    })

    const globalInventoryCall = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
      ([input]) => String(input) === '/api/v1/auth/accounts',
    )
    expect(globalInventoryCall).toBeDefined()
  })

  it('opens the reusable Account panel and auto-attaches a newly created Account', async () => {
    let created = false
    const writes: unknown[] = []
    const provider = authProvider('firecrawl', 'Firecrawl', 'api-key', apiKeyMethod())
    const account = authConnection({
      revokedAt: null,
      credentialRef: 'cred_new',
      label: 'Firecrawl - New',
    })

    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (init?.body) writes.push(JSON.parse(String(init.body)))
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: created ? [account] : [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: created ? [account] : [],
        })
      }
      if (url === '/api/v1/auth/accounts/firecrawl') {
        created = true
        return json({ data: account }, 201)
      }
      if (url === '/api/v1/auth/accounts/cred_new/test') {
        return json({
          data: {
            credential_ref: 'cred_new',
            provider_key: 'firecrawl',
            ok: true,
            status: 'connected',
            summary: 'Account verified.',
            checked_at: '2026-07-24T00:00:00Z',
            retryable: false,
            next_action: null,
            metadata: {},
          },
        })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('No services connected'))
    await clickButton(wrapper, 'Add connection')
    await clickButton(wrapper, 'Create another Account')
    await vi.waitFor(() =>
      expect(wrapper.find('input[placeholder="Service - Default"]').exists()).toBe(true),
    )
    await wrapper
      .find<HTMLInputElement>('input[placeholder="Service - Default"]')
      .setValue('Firecrawl - New')
    await wrapper.find<HTMLInputElement>('input[placeholder="sk-..."]').setValue('fc-secret')
    await clickButton(wrapper, 'Save and verify')

    await vi.waitFor(() => expect(wrapper.text()).toContain('Firecrawl - New'))
    expect(writes).toContainEqual({
      auth_method_key: 'api_key',
      display_name: 'Firecrawl - New',
      fields: { api_key: 'fc-secret' },
      attach_project_id: 1,
    })
    expect(wrapper.html()).not.toContain('fc-secret')
  })

  it.each([
    ['stripe', 'Stripe', 'This key cannot access the account verification endpoint.', 'Use a test key with the required account read permission.'],
    ['google-search-console', 'Google Search Console', "Google Search Console API is not enabled for this credential's Google Cloud project.", "Enable the Google Search Console API in the credential's Google Cloud project, then test the Account again."],
  ])('shows a saved %s verification failure after loading an attached Account', async (providerKey, label, summary, nextAction) => {
    const isGoogle = providerKey === 'google-search-console'
    const authType = isGoogle ? 'oauth' : 'api-key'
    const methodKey = isGoogle ? 'service-account' : 'api_key'
    const methods = isGoogle
      ? [{ key: methodKey, label: 'Service account', auth_type: authType, interactive: false, payload_format: 'json', fields: [] }]
      : apiKeyMethod()
    const provider = authProvider(providerKey, label, authType, methods)
    const account = {
      ...authConnection({
        revokedAt: null,
        providerKey,
        authType,
        authMethodKey: methodKey,
        credentialRef: 'cred_diagnostic',
        label: `${label} - Diagnostic`,
        lastTestedAt: '2026-09-05T00:00:00Z',
      }),
      last_test: {
        credential_ref: 'cred_diagnostic',
        provider_key: providerKey,
        ok: false,
        status: 'connected',
        summary,
        checked_at: '2026-09-05T00:00:00Z',
        retryable: false,
        next_action: nextAction,
        metadata: { authorization: 'Bearer never-render-this-canary' },
      },
    }
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts' || url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [provider], accounts: [account] })
      }
      return json({})
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()

    for (let load = 0; load < 2; load += 1) {
      const wrapper = mountConnections(router)
      await vi.waitFor(() => expect(wrapper.text()).toContain(`${label} - Diagnostic`))
      expect(wrapper.text()).toContain('Verification failed')
      expect(wrapper.text()).toContain(account.last_test.summary)
      expect(wrapper.text()).toContain(account.last_test.next_action)
      expect(wrapper.get('[aria-label="Connection status filters"]').text()).toMatch(/Needs attention\s*1/)
      expect(wrapper.text()).not.toContain('service is ready')
      expect(wrapper.text()).not.toContain('never-render-this-canary')
      expect(wrapper.get('.account-row .status').text()).toContain('Connected')
      const verdict = wrapper.get('.check-result button')
      expect(verdict.text()).toBe('Failed')
      expect(verdict.attributes('aria-label')).toBe(`Failed · ${account.display_name}`)
      expect(wrapper.get('.account-row').attributes('data-attention')).toBe('true')
      await verdict.trigger('click')
      const overview = wrapper.get('.ui-sidepanel .result')
      expect(overview.text()).toContain('Connection test failed')
      expect(overview.text()).toContain(summary)
      expect(overview.text()).toContain(nextAction)
      expect(wrapper.html()).not.toContain('never-render-this-canary')
      expect(wrapper.find('button[aria-label^="Test "]').exists()).toBe(false)
      wrapper.unmount()
    }
  })

  it('keeps a create-time verification failure visible on the connected service', async () => {
    let created = false
    const provider = authProvider('firecrawl', 'Firecrawl', 'api-key', apiKeyMethod())
    const account = authConnection({
      revokedAt: null,
      credentialRef: 'cred_new',
      label: 'Firecrawl - New',
    })

    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: created ? [account] : [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: created ? [account] : [],
        })
      }
      if (url === '/api/v1/auth/accounts/firecrawl') {
        created = true
        return json({ data: account }, 201)
      }
      if (url === '/api/v1/auth/accounts/cred_new/test') {
        return json({
          data: {
            credential_ref: 'cred_new',
            provider_key: 'firecrawl',
            ok: false,
            status: 'connected',
            summary: 'The API key could not be verified.',
            checked_at: '2026-07-24T00:00:00Z',
            retryable: false,
            next_action: 'Replace the key with one that has the required permissions.',
            metadata: {},
          },
        })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('No services connected'))
    await clickButton(wrapper, 'Add connection')
    await clickButton(wrapper, 'Create another Account')
    await vi.waitFor(() =>
      expect(wrapper.find('input[placeholder="Service - Default"]').exists()).toBe(true),
    )
    await wrapper
      .find<HTMLInputElement>('input[placeholder="Service - Default"]')
      .setValue('Firecrawl - New')
    await wrapper.find<HTMLInputElement>('input[placeholder="sk-..."]').setValue('fc-secret')
    await clickButton(wrapper, 'Save and verify')

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Firecrawl - New')
      expect(wrapper.text()).toContain(
        'The API key could not be verified. Replace the key with one that has the required permissions. The Account was saved.',
      )
      expect(wrapper.text()).not.toContain('retry verification')
    })
  })

  it('shows a failed Account attach inside the still-open Account selector', async () => {
    const provider = authProvider('cloudflare-dns', 'Cloudflare DNS', 'api-key', apiKeyMethod())
    const attachedAccount = authConnection({
      revokedAt: null,
      providerKey: 'cloudflare-dns',
      credentialRef: 'cred_cf_source',
      label: 'Cloudflare DNS - Source',
    })
    const availableAccount = {
      ...authConnection({
        revokedAt: null,
        providerKey: 'cloudflare-dns',
        credentialRef: 'cred_cf_target',
        label: 'Cloudflare DNS - Target',
      }),
      project_ids: [],
    }

    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: [attachedAccount, availableAccount],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: [attachedAccount],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts/cred_cf_target') {
        return json({ detail: 'Cloudflare access could not be attached.' }, 503)
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Cloudflare DNS - Source'))
    await clickButton(wrapper, 'Add connection')
    await clickButton(wrapper, 'Attach Account')

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Cloudflare access could not be attached.')
      expect(wrapper.text()).toContain('Choose an Account for this project.')
    })
  })

  it('keeps an unavailable inventory distinct from empty and focuses search after a successful retry', async () => {
    let online = false
    const accounts = [authConnection({ revokedAt: null, label: 'Recovered' })]
    const providers = [authProvider('firecrawl', 'Firecrawl', 'api-key', apiKeyMethod())]
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({ project_id: null, provider_key: null, providers, accounts })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        if (online) return json({ project_id: 1, provider_key: null, providers, accounts })
        return json({ detail: 'offline' }, 503)
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    await router.isReady()
    const wrapper = mountConnections(router, document.body)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Services unavailable'))
    expect(wrapper.text()).not.toContain('No services connected')
    const services = wrapper.get('section[aria-label="Services"]')
    const retry = services.findAll('button').find(button => button.text() === 'Retry')!
    retry.element.focus()
    online = true
    await retry.trigger('click')
    await vi.waitFor(() => expect(services.text()).toContain('Recovered'))
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Find a service or account')
    wrapper.unmount()
  })
})
