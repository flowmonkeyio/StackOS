import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

import ConnectionsView from './ConnectionsView.vue'
import {
  authProvider,
  authConnection,
  slackBotMethod,
  catalogJson,
  clickButton,
  mountConnections,
  json,
} from './connections/connectionsViewTestSupport'

const ORIG_FETCH = globalThis.fetch

describe('ConnectionsView ingress and topology', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('does not turn unavailable topology and ingress reads into zero or setup conclusions', async () => {
    globalThis.fetch = vi.fn(async input => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url.includes('/connections/accounts') || url === '/api/v1/auth/accounts')
        return json({ project_id: url.includes('/projects/') ? 1 : null, providers: [], accounts: [] })
      return json({ detail: 'Fixture read unavailable' }, 503)
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/projects/:id/connections', component: ConnectionsView },
    ] })
    await router.push('/projects/1/connections')
    const wrapper = mountConnections(router)
    try {
      await vi.waitFor(() => expect(wrapper.text()).toContain('Fixture read unavailable'))
      for (const section of ['bots', 'channels', 'destinations', 'handoff-rules', 'connectivity'])
        expect(wrapper.get('#cs-subnav-' + section).text()).not.toMatch(/\d/)
      expect(wrapper.text()).not.toContain('0 configured')
      expect(wrapper.text()).not.toContain('0 visible')
      expect(wrapper.text()).not.toContain('Needs setup')
      expect(wrapper.get('#cs-subnav-services').text()).toMatch(/Services\s*0$/)
      expect(wrapper.text()).toContain('No services connected')
      for (const name of ['BotsPanel', 'ChannelsPanel', 'DestinationsPanel', 'HandoffRulesPanel']) {
        expect(wrapper.findComponent({ name }).findComponent({ name: 'UiCountBadge' }).exists()).toBe(false)
      }
      expect(wrapper.find('[aria-label="Channel list"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('keeps successful summary and panel counts known when only Destinations fails', async () => {
    globalThis.fetch = vi.fn(async input => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse
      if (url.includes('/connections/accounts') || url === '/api/v1/auth/accounts')
        return json({ project_id: url.includes('/projects/') ? 1 : null, providers: [], accounts: [] })
      if (url.includes('communicationTarget.list')) return json({ detail: 'Destinations unavailable' }, 503)
      if (url.includes('communicationProfile.list')) return json({ items: [{
        record_id: 1, project_id: 1, profile_ref: 'communication-profile:fixture', key: 'fixture', enabled: true,
        identity: { display_name: 'Fixture bot' }, provider_facets: {}, access_policy: {}, trigger_policy: {},
        response_policy: {}, metadata_json: {}, agent_guidance: {}, binding_status: 'ready', binding_issues: [],
      }] })
      if (url.includes('ingressEndpoint.status')) return json({ configured: false, ready: false, endpoint: null, routes: [], notes: [] })
      return json({ items: [] })
    }) as typeof fetch
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/projects/:id/connections', component: ConnectionsView },
    ] })
    await router.push('/projects/1/connections?section=channels')
    const wrapper = mountConnections(router)
    try {
      await vi.waitFor(() => expect(wrapper.get('#cs-subnav-bots').text()).toMatch(/Bots\s*1$/))
      expect(wrapper.get('#cs-subnav-channels').text()).toMatch(/Channels\s*0$/)
      expect(wrapper.get('#cs-subnav-destinations').text()).not.toMatch(/\d/)
      expect(wrapper.findComponent({ name: 'BotsPanel' }).findComponent({ name: 'UiCountBadge' }).text()).toBe('1')
      expect(wrapper.findComponent({ name: 'ChannelsPanel' }).findComponent({ name: 'UiCountBadge' }).text()).toBe('0')
      expect(wrapper.findComponent({ name: 'DestinationsPanel' }).findComponent({ name: 'UiCountBadge' }).exists()).toBe(false)
      expect(wrapper.findComponent({ name: 'ChannelsPanel' }).text()).not.toContain('Destinations unavailable')
      expect(wrapper.findComponent({ name: 'DestinationsPanel' }).text()).toContain('Destinations unavailable')
    } finally { wrapper.unmount() }
  })

  it('renders bots, channels, destinations, and connectivity in plain language', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse

      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [authProvider('slack-bot', 'Slack Bot', 'bot-token', slackBotMethod())],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({
          project_id: 1,
          provider_key: null,
          providers: [],
          accounts: [
            authConnection({
              revokedAt: null,
              providerKey: 'slack-bot',
              credentialRef: 'cred_slack',
              authType: 'bot-token',
              authMethodKey: 'bot-token',
              label: 'Demo Workspace',
              account: {
                provider_account_id: 'T123',
                display_name: 'Demo Workspace',
                metadata_json: { team: 'Demo Workspace', bot_id: 'B123', user_id: 'U_BOT' },
              },
            }),
          ],
        })
      }
      if (url === '/api/v1/operations/communicationProfile.list/call') {
        return json({
          items: [
            {
              record_id: 20,
              project_id: 1,
              profile_ref: 'communication-profile:workspace-slack',
              key: 'workspace-slack',
              enabled: true,
              identity: { display_name: 'Workspace Slack Bot' },
              agent_guidance: {},
              provider_facets: { 'slack-bot': { bot_user_id: 'U_BOT' } },
              access_policy: {
                user_mode: 'allowlist',
                allowed_user_refs: ['slack-user:U111'],
              },
              trigger_policy: {},
              response_policy: {},
              metadata_json: {},
            },
          ],
          next_cursor: null,
          total_estimate: 1,
        })
      }
      if (url === '/api/v1/operations/communicationTarget.list/call') {
        return json({
          items: [
            {
              record_id: 60,
              project_id: 1,
              target_ref: 'communication-target:slack-roadmap',
              key: 'slack-roadmap',
              display_name: 'Slack #roadmap',
              provider_key: 'slack-bot',
              surface_ref: 'slack-channel:C123',
              profile_ref: 'communication-profile:workspace-slack',
              thread_ref: null,
              enabled: true,
              action_ref: 'communications.slack-bot.message.send',
              action_input_defaults: { surface_ref: 'slack-channel:C123' },
              send_policy: {
                mode: 'explicit-target',
                allowed_profile_refs: ['communication-profile:workspace-slack'],
                allowed_invoker_refs: ['slack-user:U111'],
              },
              metadata_json: {},
            },
          ],
          next_cursor: null,
          total_estimate: 1,
        })
      }
      if (url === '/api/v1/operations/communicationSurface.list/call') {
        return json({
          items: [
            {
              record_id: 50,
              project_id: 1,
              surface_ref: 'slack-channel:C123',
              channel_ref: 'slack-channel:C123',
              provider_key: 'slack-bot',
              kind: 'slack-channel',
              display_name: 'Roadmap channel',
              ingest_enabled: true,
              send_enabled: true,
              capabilities: { can_read: true, can_write: true, can_thread: true },
              audience: 'internal',
              intent: {
                category: 'roadmap-planning',
                summary: 'Internal roadmap planning and critical architecture alignment.',
              },
              agent_guidance: {
                default_instructions: 'Keep sensitive customer data out of this channel.',
              },
              data_scope: { classification: 'internal' },
              external_context: {},
              metadata_json: {},
            },
          ],
          next_cursor: null,
          total_estimate: 1,
        })
      }
      if (url === '/api/v1/operations/ingressEndpoint.status/call') {
        return json({
          configured: true,
          ready: true,
          endpoint: {
            driver: 'local-tunnel',
            status: 'running',
            public_base_url: 'https://example.ngrok-free.app',
          },
          routes: [
            {
              provider_key: 'slack-bot',
              profile_key: 'workspace-slack',
              ingress_url: 'https://example.ngrok-free.app/api/v1/ingress/slack/1/workspace-slack',
              remote_status: 'manual_provider_update_required',
              action_required: true,
              next_action: {
                kind: 'manual-provider-update',
                label: 'Copy webhook URL',
                title: 'Update Slack webhook for workspace-slack',
                instructions:
                  'Copy this URL into the Slack app Event Subscriptions Request URL and Interactivity Request URL fields.',
                url: 'https://example.ngrok-free.app/api/v1/ingress/slack/1/workspace-slack',
                provider_fields: ['Event Subscriptions Request URL', 'Interactivity Request URL'],
              },
            },
          ],
          notes: [],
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
    await vi.waitFor(() => expect(wrapper.text()).toContain('Workspace Slack Bot'))

    // Bots — provider-neutral identity, labelled by provider.
    expect(wrapper.text()).toContain('Slack')
    expect(wrapper.get('[aria-label="Bots"]').text()).toContain('0 channels · 1 user')
    expect(wrapper.get('[aria-label="Bots"]').text()).not.toContain('1 users')
    // Channels — surface with audience and plain-language sensitivity.
    expect(wrapper.text()).toContain('Roadmap channel')
    expect(wrapper.text()).toContain('Internal')
    // Destinations — named target resolving to a channel.
    expect(wrapper.text()).toContain('Slack #roadmap')
    expect(wrapper.text()).toContain('slack-channel:C123')
    // Connectivity — per-bot route status, humanized.
    expect(wrapper.text()).toContain('Manual update needed')
    // Provider attention is scoped to the exact route instead of a project-wide warning.
    expect(wrapper.text()).toContain('Slack requires manual webhook update')
    expect(wrapper.text()).toContain('I’ve updated Slack')
    expect(wrapper.text()).not.toContain('workspace-slack needs its webhook URL copied')
    await wrapper.get('#cs-subnav-channels').trigger('click')
    const filter = wrapper.get<HTMLInputElement>('input[aria-label="Find channels"]')
    await filter.setValue('unlisted')
    expect(wrapper.get('[aria-label="Channels"]').text()).toContain('No matches')
    await filter.setValue('Roadmap')
    await clickButton(wrapper, 'Roadmap channel')
    expect(wrapper.get('[role="dialog"]').text()).toContain('Internal roadmap planning and critical architecture alignment.')
    await clickButton(wrapper, 'Close')
    expect(filter.element.value).toBe('Roadmap')
  })

  it('configures local-tunnel connectivity and runs a discovery pass', async () => {
    const posted: Array<{ url: string; body: Record<string, unknown> }> = []
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      if (init?.body) posted.push({ url, body: JSON.parse(String(init.body)) })
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse

      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [authProvider('slack-bot', 'Slack Bot', 'bot-token', slackBotMethod())],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/operations/ingressEndpoint.status/call') {
        return json({ configured: false, ready: false, endpoint: null, routes: [], notes: [] })
      }
      if (url === '/api/v1/operations/ingressEndpoint.configure/call') {
        return json({ data: {}, run_id: null, project_id: 1 })
      }
      if (url === '/api/v1/operations/ingressEndpoint.refresh/call') {
        return json({ data: {}, run_id: null, project_id: 1 })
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
    await clickButton(wrapper, 'Set up')
    await clickButton(wrapper, 'Save')

    // configure resolves first, then the discovery refresh — wait for both.
    await vi.waitFor(() =>
      expect(
        posted.some((call) => call.url.endsWith('/operations/ingressEndpoint.refresh/call')),
      ).toBe(true),
    )
    const configure = posted.find((call) =>
      call.url.endsWith('/operations/ingressEndpoint.configure/call'),
    )
    expect(configure?.body).toMatchObject({
      arguments: {
        driver: 'local-tunnel',
        driver_config: expect.objectContaining({ provider: 'ngrok' }),
      },
    })
  })

  it('does not report local-tunnel connectivity as configured when discovery fails', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse

      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [authProvider('slack-bot', 'Slack Bot', 'bot-token', slackBotMethod())],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/operations/ingressEndpoint.status/call') {
        return json({ configured: false, ready: false, endpoint: null, routes: [], notes: [] })
      }
      if (url === '/api/v1/operations/ingressEndpoint.configure/call') {
        return json({ data: {}, run_id: null, project_id: 1 })
      }
      if (url === '/api/v1/operations/ingressEndpoint.refresh/call') {
        return json({
          data: {
            endpoint: {
              driver: 'local-tunnel',
              status: 'failed',
              public_base_url: null,
              local_base_url: 'http://127.0.0.1:5180',
            },
            routes: [],
            provider_results: [],
            updated_profile_refs: [],
          },
          run_id: null,
          project_id: 1,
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
    await clickButton(wrapper, 'Set up')
    await clickButton(wrapper, 'Save')

    await vi.waitFor(() => expect(wrapper.text()).toContain('No public address was discovered'))
    expect(wrapper.text()).not.toContain('Connectivity configured.')
  })

  it('refreshes manual provider routes without attempting a provider webhook write', async () => {
    const posted: Array<{ url: string; body: Record<string, unknown> }> = []
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      if (init?.body) posted.push({ url, body: JSON.parse(String(init.body)) })
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse

      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [authProvider('slack-bot', 'Slack Bot', 'bot-token', slackBotMethod())],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [], accounts: [] })
      }
      if (url === '/api/v1/operations/communicationProfile.list/call') {
        return json({ items: [], next_cursor: null, total_estimate: 0 })
      }
      if (url === '/api/v1/operations/communicationTarget.list/call') {
        return json({ items: [], next_cursor: null, total_estimate: 0 })
      }
      if (url === '/api/v1/operations/communicationSurface.list/call') {
        return json({ items: [], next_cursor: null, total_estimate: 0 })
      }
      if (url === '/api/v1/operations/communicationRoute.list/call') {
        return json({ items: [], next_cursor: null, total_estimate: 0 })
      }
      if (url === '/api/v1/operations/ingressEndpoint.status/call') {
        return json({
          configured: true,
          ready: true,
          endpoint: {
            driver: 'public-url',
            status: 'running',
            public_base_url: 'https://stackos.example.com',
          },
          routes: [
            {
              provider_key: 'slack-bot',
              profile_key: 'slack-bot',
              ingress_url: 'https://stackos.example.com/api/v1/ingress/slack/1/slack-bot',
              remote_status: 'manual_provider_update_required',
            },
          ],
          notes: [],
        })
      }
      if (url === '/api/v1/operations/ingressEndpoint.sync/call') {
        return json({
          data: {
            endpoint: {
              driver: 'public-url',
              status: 'running',
              public_base_url: 'https://stackos.example.com',
              local_base_url: 'http://127.0.0.1:5180',
            },
            routes: [],
            provider_results: [
              {
                provider_key: 'slack-bot',
                profile_key: 'slack-bot',
                status: 'manual_provider_update_required',
                request_url: 'https://stackos.example.com/api/v1/ingress/slack/1/slack-bot',
              },
            ],
            updated_profile_refs: ['communication-profile:slack-bot'],
          },
          run_id: null,
          project_id: 1,
        })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections?section=connectivity')
    await router.isReady()

    const wrapper = mountConnections(router)
    await vi.waitFor(() =>
      expect(
        posted.some((call) => call.url.endsWith('/operations/ingressEndpoint.status/call')),
      ).toBe(true),
    )
    await vi.waitFor(() =>
      expect(
        wrapper.findAll('button').some((button) => button.text().trim() === 'Refresh routes'),
      ).toBe(true),
    )
    await clickButton(wrapper, 'Refresh routes')

    await vi.waitFor(() =>
      expect(wrapper.text()).toContain('Slack (slack-bot) needs manual webhook update.'),
    )
    expect(wrapper.text()).toContain('Slack requires manual webhook update.')
    expect(wrapper.text()).toContain('Copy webhook URL')
    const sync = posted.find((call) => call.url.endsWith('/operations/ingressEndpoint.sync/call'))
    expect(sync?.body).toMatchObject({
      arguments: {
        project_id: 1,
      },
    })
    await clickButton(wrapper, 'I’ve updated Slack')
    expect(posted.some(call => call.url.includes('confirmManualUpdate'))).toBe(false)
    expect(wrapper.get('[role="dialog"]').text()).toContain('https://stackos.example.com/api/v1/ingress/slack/1/slack-bot')
    await clickButton(wrapper, 'Confirm update')
    await vi.waitFor(() =>
      expect(
        posted.some((call) =>
          call.url.endsWith('/operations/ingressEndpoint.confirmManualUpdate/call'),
        ),
      ).toBe(true),
    )
    const confirmation = posted.find((call) =>
      call.url.endsWith('/operations/ingressEndpoint.confirmManualUpdate/call'),
    )
    expect(confirmation?.body).toMatchObject({
      arguments: {
        provider_key: 'slack-bot',
        profile_key: 'slack-bot',
        ingress_url: 'https://stackos.example.com/api/v1/ingress/slack/1/slack-bot',
        response_mode: 'raw',
      },
    })
  })

  it('does not offer a manual provider copy action for local-only ingress routes', async () => {
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      const catalogResponse = catalogJson(url)
      if (catalogResponse) return catalogResponse

      if (url === '/api/v1/auth/accounts') {
        return json({
          project_id: null,
          provider_key: null,
          providers: [],
          accounts: [],
        })
      }
      if (url === '/api/v1/projects/1/connections/accounts') {
        return json({ project_id: 1, provider_key: null, providers: [], accounts: [] })
      }
      if (
        [
          '/api/v1/operations/communicationProfile.list/call',
          '/api/v1/operations/communicationTarget.list/call',
          '/api/v1/operations/communicationSurface.list/call',
          '/api/v1/operations/communicationRoute.list/call',
        ].includes(url)
      ) {
        return json({ items: [], next_cursor: null, total_estimate: 0 })
      }
      if (url === '/api/v1/operations/ingressEndpoint.status/call') {
        return json({
          configured: true,
          ready: false,
          endpoint: {
            driver: 'local-tunnel',
            status: 'running',
            public_base_url: null,
            local_base_url: 'http://127.0.0.1:5180',
          },
          routes: [
            {
              provider_key: 'slack-bot',
              profile_key: 'slack-bot',
              local_url: 'http://127.0.0.1:5180/api/v1/ingress/slack/1/slack-bot',
              remote_status: 'manual_provider_update_required',
              action_required: true,
              next_action: {
                kind: 'manual-provider-update',
                label: 'Copy webhook URL',
                title: 'Update Slack webhook for slack-bot',
                instructions:
                  'Copy this URL into the Slack app Event Subscriptions Request URL and Interactivity Request URL fields.',
                url: null,
                provider_fields: ['Event Subscriptions Request URL', 'Interactivity Request URL'],
              },
            },
          ],
          notes: [],
        })
      }
      return json({})
    }) as typeof fetch

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/1/connections?section=connectivity')
    await router.isReady()

    const wrapper = mountConnections(router)

    await vi.waitFor(() => expect(wrapper.text()).toContain('Manual update needed'))
    expect(wrapper.text()).toContain(
      'Configure a public address before updating Slack in the provider console.',
    )
    expect(wrapper.findAll('button').map((button) => button.text().trim())).not.toContain(
      'Copy webhook URL',
    )
  })
})
