import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import ConnectionsView from './ConnectionsView.vue'
import type { SchemaAuthProviderOut } from '@/api'
import { useStackOsCatalogStore } from '@/stores/plugins'
import {
  authConnection,
  authProvider,
  catalogJson,
  clickButton,
  interactiveMethod,
  json,
  mountConnections,
} from './connections/connectionsViewTestSupport'

const ORIG_FETCH = globalThis.fetch

const coreScopes = ['crm.contacts.read', 'crm.contacts.write']
const providerConfig = {
  scope_bundles: {
    sales: { optional_scopes: ['crm.leads.read', 'crm.leads.write'] },
    marketing: { optional_scopes: ['forms'] },
    bulk: { optional_scopes: ['crm.export'] },
    webhooks: { optional_scopes: [] },
    automation: { optional_scopes: ['automation'] },
    transactional: { optional_scopes: ['transactional-email'] },
  },
  readiness_groups: {
    'crm-core': { label: 'CRM Core', required_scopes: coreScopes },
    sales: { label: 'Sales', source_bundle: 'sales' },
    marketing: { label: 'Marketing', source_bundle: 'marketing' },
    bulk: { label: 'Bulk', source_bundle: 'bulk' },
    webhooks: {
      label: 'Webhooks',
      source_bundle: 'webhooks',
      prerequisites: ['oauth-app', 'public-ingress', 'signature-validation'],
    },
    automation: {
      label: 'Custom Workflow Automation',
      source_bundle: 'automation',
      prerequisites: ['oauth-app', 'public-ingress', 'signature-validation'],
    },
    transactional: {
      label: 'Transactional Communications',
      source_bundle: 'transactional',
      prerequisites: ['transactional-email-addon', 'consent-policy'],
    },
  },
  setup: {
    setup_note: 'Register the OAuth app and grant the selected capability bundles.',
    local_setup_label: 'Connect CRM in StackOS',
    local_setup_note: 'Reconnect after selecting more optional capabilities.',
    console_url: 'https://provider.example/developer/apps',
    credential_url: 'https://provider.example/docs/oauth',
    callback_url: 'https://auth.stackos.example/api/v1/auth/oauth/callback',
    callback_note: 'The HTTPS relay returns the browser to the local Connections view.',
    repair_note: 'Reconnect for missing scopes and verify provider entitlements.',
  },
}

describe('ConnectionsView provider readiness', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it.each(['Refresh', 'search'])('retains the filter and restores only pending focus to %s after refresh', async (target) => {
    const pending = deferred<Response>()
    const providers = [authProvider('firecrawl', 'Firecrawl', 'api-key')]
    const snapshot = (label: string) => ({
      project_id: 1, providers, accounts: [authConnection({ revokedAt: null, label })],
    })
    let reads = 0
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts') return json(snapshot('Team account'))
      if (url === '/api/v1/projects/1/connections/accounts') {
        return ++reads === 1 ? json(snapshot('Team account')) : pending.promise
      }
      return catalogJson(url) ?? json({})
    }) as typeof fetch
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections')
    const wrapper = mountConnections(router, document.body)
    await vi.waitFor(() => expect(wrapper.text()).toContain('Team account'))
    const search = wrapper.get<HTMLInputElement>('input[aria-label="Find a service or account"]')
    await search.setValue('Team')
    const refresh = wrapper.findAll('button').find(button => button.text() === 'Refresh')!
    refresh.element.focus()
    await refresh.trigger('click')
    await vi.waitFor(() => expect(refresh.element.disabled).toBe(true))
    // Browsers drop focus while the button is disabled. Model that in jsdom.
    refresh.element.blur()
    if (target === 'search') search.element.focus()
    expect(wrapper.text()).toContain('Team account')
    pending.resolve(json(snapshot('Team workspace')))
    await vi.waitFor(() => expect(wrapper.text()).toContain('Team workspace'))
    expect(reads).toBe(2)
    expect(search.element.value).toBe('Team')
    expect(refresh.element.disabled).toBe(false)
    expect(document.activeElement === (target === 'Refresh' ? refresh.element : search.element)).toBe(true)
    wrapper.unmount()
  })

  it('renders manifest-driven capabilities and setup guidance without provider-specific UI', async () => {
    const provider = authProvider(
      'crm-provider',
      'CRM Provider',
      'oauth',
      interactiveMethod(),
      providerConfig,
    )
    provider.plugin_slug = 'gtm'

    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/plugins?project_id=1&compact=true') {
        return json([
          {
            id: 1,
            slug: 'gtm',
            name: 'GTM',
            version: '0.1.0',
            description: '',
            source: 'builtin',
            manifest_json: {},
            enabled_for_project: true,
            created_at: '2026-07-22T00:00:00Z',
            updated_at: '2026-07-22T00:00:00Z',
          },
        ])
      }
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [provider],
          accounts: [
            authConnection({
              revokedAt: null,
              providerKey: 'crm-provider',
              credentialRef: 'cred_crm_provider',
              authType: 'oauth',
              authMethodKey: 'oauth2',
              label: 'Primary CRM',
              scopes: [...coreScopes, 'crm.leads.read', 'automation'],
            }),
          ],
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
    await vi.waitFor(() => expect(wrapper.find('[aria-label^="Manage "]').exists()).toBe(true))
    await clickButton(wrapper, 'Manage')
    await vi.waitFor(() => expect(wrapper.get('[role="dialog"]').text()).toContain('Capability readiness'))

    for (const label of [
      'CRM Core',
      'Sales',
      'Marketing',
      'Bulk',
      'Webhooks',
      'Custom Workflow Automation',
      'Transactional Communications',
    ]) {
      expect(wrapper.text()).toContain(label)
    }
    const states = wrapper.findAll('[data-kind="readiness"]').map((badge) => badge.text().trim())
    expect(states).toEqual([
      'Ready',
      'Missing scopes',
      'Not enabled',
      'Not enabled',
      'Operator checklist',
      'Operator checklist',
      'Not enabled',
    ])
    expect(wrapper.text()).toContain('OAuth App, Public Ingress, Signature Validation')

    expect(wrapper.get('[role="dialog"]').text()).toContain('Edit settings')
    expect(wrapper.text()).not.toContain('Reconnect guidance')
  })

  it('clears the previous project before the new connection request can resolve', async () => {
    const provider: SchemaAuthProviderOut = {
      id: 1,
      plugin_id: 1,
      plugin_slug: 'utils',
      key: 'firecrawl',
      name: 'Firecrawl',
      description: '',
      auth_type: 'api-key',
      auth_methods: [],
      scopes: [],
      config_json: {},
    }
    const projectTwo = deferred<Response>()
    const calls: string[] = []
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      calls.push(url)
      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [provider],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/2/connections/accounts') {
        return projectTwo.promise
      }
      return json({})
    }) as typeof fetch

    const catalog = useStackOsCatalogStore()
    catalog.authProviders = [provider]
    catalog.authStatus = {
      summary_only: false,
      project_id: 1,
      provider_key: null,
      providers: [provider],
      accounts: [
        authConnection({
          revokedAt: null,
          credentialRef: 'cred_alpha',
          label: 'Alpha only connection',
        }),
      ],
    }
    catalog.connectionProjectId = 1

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/2/connections?section=services')
    await router.isReady()

    const wrapper = mountConnections(router)

    expect(catalog.authStatus).toBeNull()
    expect(wrapper.text()).not.toContain('Alpha only connection')
    expect(calls).toContain('/api/v1/auth/accounts')
    await vi.waitFor(() => expect(calls).toContain('/api/v1/projects/2/connections/accounts'))
    expect(wrapper.text()).not.toContain('Alpha only connection')

    projectTwo.resolve(
      json({
        project_id: 2,
        provider_key: null,
        providers: [provider],
        accounts: [
          authConnection({
            revokedAt: null,
            credentialRef: 'cred_beta',
            label: 'Beta connection',
          }),
        ],
      }),
    )
    await vi.waitFor(() => expect(wrapper.text()).toContain('Beta connection'))

    expect(wrapper.text()).not.toContain('Alpha only connection')
    wrapper.unmount()
  })
})

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  const promise = new Promise<T>((next) => {
    resolve = next
  })
  return { promise, resolve }
}
