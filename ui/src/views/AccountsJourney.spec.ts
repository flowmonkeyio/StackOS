import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import AccountsView from './AccountsView.vue'
import ConnectionsView from './ConnectionsView.vue'
import AccountInspector from './accounts/AccountInspector.vue'
import { authConnection, authProvider, interactiveMethod, json, slackBotMethod } from './connections/connectionsViewTestSupport'
import { withDialogHistory } from '@/lib/dialogHistory'

const originalFetch = globalThis.fetch
const providers = [authProvider('firecrawl', 'Firecrawl', 'api-key'), authProvider('mail', 'Mail', 'oauth2', interactiveMethod())]
const ref = 'cred_firecrawl'
const accountsUrl = '/api/v1/auth/accounts'
const projectUrl = '/api/v1/projects/1/connections/accounts'
const usage = '/operations/communicationProfile.accountUsage/call'
const account = authConnection({ revokedAt: null, label: 'Research index', credentialRef: ref })
const last = {
  credential_ref: ref, provider_key: 'firecrawl', status: 'connected', ok: false,
  summary: 'Check failed.', next_action: 'Review permissions.', checked_at: '2026-12-15T02:15:00Z',
}
const fresh = { ...last, ok: true, summary: 'Check passed.', next_action: '' }
function inventory(result = last) {
  return { providers, accounts: [{ ...account, last_test: result, last_tested_at: result.checked_at }] }
}

function deferred() {
  let resolve!: (data: Response) => void
  const promise = new Promise<Response>(yes => { resolve = yes })
  return { promise, resolve }
}
let wrapper: ReturnType<typeof mount>
const page = () => new DOMWrapper(document.body)
const drawer = () => page().get('.ui-sidepanel')
function findButton(label: string, root: Pick<DOMWrapper<Element>, 'findAll'> = drawer()) {
  const button = root.findAll('button').find(el => el.attributes('aria-label') === label || el.text() === label)
  expect(button, label).toBeDefined()
  return button!
}
async function open(path = '/accounts') {
  const router = createRouter({
    history: withDialogHistory(createMemoryHistory()),
    routes: [{ path: '/accounts', component: AccountsView }, { path: '/projects/:id/connections', component: ConnectionsView }],
  })
  await router.push(path)
  wrapper = mount({ template: '<RouterView :key="$route.path"/>' }, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return router
}
function reads(overrides: (url: string, init?: RequestInit) => Response | Promise<Response> | void) {
  const requests: string[] = []
  globalThis.fetch = vi.fn(async (input, init) => {
    const url = String(input)
    requests.push(url)
    const override = overrides(url, init)
    if (override) return override
    if (url === '/api/v1/projects') return json([])
    if (url === accountsUrl) return json(inventory())
    if (url === projectUrl) return json({ project_id: 1, ...inventory() })
    if (url.endsWith(usage)) return json({ uses: [] })
    if (url.includes('ingressEndpoint.status')) return json({ routes: [] })
    if (url.includes('/operations/')) return json({ items: [] })
    return json([])
  }) as typeof fetch
  return requests
}
beforeEach(() => setActivePinia(createPinia()))
afterEach(() => {
  wrapper?.unmount()
  document.body.replaceChildren()
  globalThis.fetch = originalFetch
  vi.restoreAllMocks()
})

describe('Account drawers', () => {
  it('moves from setup to the saved record without changing the drawer when verification fails', async () => {
    const check = deferred()
    let saved = false
    const requests = reads(url => {
      if (url === accountsUrl) return json(saved ? inventory() : { providers, accounts: [] })
      if (url === accountsUrl + '/firecrawl') {
        saved = true
        return json({ data: account })
      }
      if (url === accountsUrl + '/' + ref + '/test') return check.promise
    })
    await open()
    await findButton('Add Account', page()).trigger('click')
    await drawer().get('[data-service="firecrawl"]').trigger('click')
    const frame = drawer().element
    await drawer().get('#account-display-name').setValue('Research index')
    await drawer().get('input[type=password]').setValue('synthetic-key')
    await findButton('Save and verify').trigger('click')
    await flushPromises()
    expect(requests.filter(url => url.endsWith('/test'))).toHaveLength(1)
    expect(findButton('Save and verify').attributes('aria-busy')).toBe('true')
    check.resolve(json({ data: last }))
    await flushPromises()
    expect(drawer().element).toBe(frame)
    expect(drawer().text()).toContain('Research index')
    expect(drawer().text()).toContain('Connection test failed')
    expect(findButton('Review settings').attributes('disabled')).toBeUndefined()
    expect(findButton('Test Account').attributes('disabled')).toBeUndefined()
    expect(requests.filter(url => url.endsWith('/firecrawl'))).toHaveLength(1)
    expect(page().html()).not.toContain('synthetic-key')
  })

  it('gives a readable recovery instruction and keeps the request id after a generic daemon error', async () => {
    const requests = reads(url => {
      if (url === accountsUrl) return json({ detail: 'operation handler failed. Request id: fixture-500.' }, 500)
    })
    await open()
    expect(page().text()).toContain('Accounts unavailable')
    expect(page().text()).toContain('Retry to load')
    expect(page().text()).toContain('fixture-500')
    expect(requests.filter(url => url === accountsUrl)).toHaveLength(1)
  })

  it('loads current project details for a Home row and never substitutes an unrelated account', async () => {
    const pending = deferred()
    const requests = reads(url => {
      if (url === projectUrl) return pending.promise
    })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
    await router.push('/')
    wrapper = mount(AccountInspector, { props: { accountRef: ref, projectId: 1 }, attachTo: document.body, global: { plugins: [router] } })
    await flushPromises()
    expect(requests).toContain(projectUrl)
    expect(drawer().find('[role="status"]').exists()).toBe(true)
    expect(drawer().text()).not.toContain('Research index')
    pending.resolve(json({ project_id: 1, providers, accounts: [{ ...account, credential_ref: 'cred_other' }] }))
    await flushPromises()
    expect(drawer().text()).toContain('no longer available')
    expect(drawer().text()).not.toContain('Research index')
    await findButton('Close').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it.each(['accounts', 'project-connections'])('retains one saved OAuth Account through failed authorization and retries from %s', async surface => {
    const project = surface === 'project-connections'
    let saved = false
    let consentAvailable = false
    const consent = 'https://consent.example.test/authorize'
    const mail = authConnection({
      revokedAt: null, credentialRef: 'cred_mail', providerKey: 'mail', authMethodKey: 'oauth2',
      authType: 'oauth2', label: 'Office mail', status: 'expired', setupRequired: true,
    })
    const navigate = vi.spyOn(window, 'open').mockImplementation(() => null)
    const requests = reads(url => {
      if (url === accountsUrl || url === projectUrl) return json({ providers, accounts: saved ? [mail] : [] })
      if (url === accountsUrl + '/mail') {
        saved = true
        return json({ data: mail })
      }
      if (url === accountsUrl + '/mail/start') {
        if (!consentAvailable) return json({ detail: 'Consent unavailable' }, 503)
        return json({ data: { credential_ref: mail.credential_ref, authorization_url: consent } })
      }
    })
    await open(project ? '/projects/1/connections' : '/accounts')
    await findButton(project ? 'Add connection' : 'Add Account', page()).trigger('click')
    if (project) await findButton('Create another Account').trigger('click')
    await drawer().get('[data-service="mail"]').trigger('click')
    const keys = drawer().findAll<HTMLInputElement>('input[type="password"]')
    expect(keys).toHaveLength(2)
    for (const field of keys) await field.setValue('synthetic-key')
    await findButton('Connect').trigger('click')
    await flushPromises()
    expect(drawer().text()).toContain('Consent unavailable')
    expect(drawer().text()).toContain('Account saved.')
    expect(keys.every(field => !field.element.value)).toBe(true)
    await findButton('Reconnect').trigger('click')
    await flushPromises()
    expect(navigate).not.toHaveBeenCalled()
    consentAvailable = true
    await findButton('Reconnect').trigger('click')
    await flushPromises()
    expect(requests.filter(url => url === accountsUrl + '/mail')).toHaveLength(1)
    expect(requests.filter(url => url === accountsUrl + '/mail/start')).toHaveLength(3)
    expect(requests).not.toContain(accountsUrl + '/cred_mail')
    expect(navigate).toHaveBeenCalledExactlyOnceWith(consent, '_self', 'noopener,noreferrer')
    // Dismissing the drawer before the navigation commits would trigger Back.
    expect(drawer().text()).toContain('Reconnect')
    for (const [url, init] of vi.mocked(fetch).mock.calls) {
      if (String(url).endsWith('/start')) {
        expect(init?.body).not.toContain('synthetic-key')
        expect(JSON.parse(String(init?.body))).toMatchObject({ credential_ref: 'cred_mail', return_surface: surface })
      }
    }
    await findButton('Cancel').trigger('click')
    await flushPromises()
    await findButton('Manage Office mail', page()).trigger('click')
    expect(findButton('Reconnect').attributes('disabled')).toBeUndefined()
  })

  it('won’t substitute another attachable account for a missing direct-link selection', async () => {
    const requests = reads(url => {
      if (url === projectUrl) return json({ project_id: 1, providers, accounts: [] })
      if (url === accountsUrl) return json({ providers, accounts: [{ ...account, project_ids: [] }] })
    })
    const router = await open('/projects/1/connections?attach=missing&provider_key=firecrawl')
    expect(drawer().text()).toContain('no longer available')
    expect(findButton('Attach Account').attributes('disabled')).toBeDefined()
    await findButton('Cancel').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    expect(requests.some(url => url.includes(projectUrl + '/'))).toBe(false)
  })

  it('retains an endpoint draft through a cancelled Back and discards it only on confirmation', async () => {
    const original = 'http://127.0.0.1:4041/api/endpoints'
    const requests = reads(url => {
      if (url.includes('ingressEndpoint.status')) return json({
        endpoint: { driver: 'local-tunnel', driver_config: { discovery_url: original } }, routes: [],
      })
    })
    const router = await open('/projects/1/connections?section=connectivity')
    await findButton('Set up', page()).trigger('click')
    const field = drawer().get<HTMLInputElement>('input[type=url]')
    await field.setValue('https://fixture.invalid')
    router.back()
    await flushPromises()
    expect(page().text()).toContain('Discard endpoint changes?')
    await findButton('Keep editing', page()).trigger('click')
    expect(field.element.value).toBe('https://fixture.invalid')
    await findButton('Cancel').trigger('click')
    await findButton('Discard changes', page()).trigger('click')
    await flushPromises()
    expect(page().find('[role="dialog"]').exists()).toBe(false)
    expect(requests.some(url => url.includes('ingressEndpoint.configure'))).toBe(false)
    await findButton('Set up', page()).trigger('click')
    expect(drawer().get<HTMLInputElement>('input[type=url]').element.value).toBe(original)
  })

  it.each([
    { prior: last, previous: 'failed', next: fresh, current: 'passed' },
    { prior: fresh, previous: 'passed', next: last, current: 'failed' },
  ])('identifies the previous $previous check throughout a pending Account test', async ({ prior, previous, next, current }) => {
    const testing = deferred()
    let result = prior
    reads(url => {
      if (url === accountsUrl) return json(inventory(result))
      if (url === accountsUrl + '/' + ref + '/test') return testing.promise
    })
    await open()
    await findButton('Manage Research index', page()).trigger('click')
    await flushPromises()
    await findButton('Test Account').trigger('click')
    const status = () => drawer().get('.result [role="status"]').text()
    expect(status()).toContain('Testing connection')
    expect(status()).toContain('Previous test ' + previous)
    expect(drawer().get('.account-tools').text()).toContain('Testing')
    expect(drawer().text()).not.toContain('Connection test ' + previous)
    expect(drawer().text()).not.toContain(prior.summary)
    if (prior.next_action) expect(drawer().text()).not.toContain(prior.next_action)
    expect(drawer().get('.result').text()).toContain('Checking the saved settings for this account.')
    result = next
    testing.resolve(json({ data: result }))
    await flushPromises()
    expect(status()).toContain('Connection test ' + current)
    expect(drawer().get('.result').text()).not.toContain(prior.summary)
    expect(drawer().text()).not.toContain('Previous test')
  })

  it('separates test evidence and account state, protects duplicate checks and retains an edit across Back', async () => {
    const testing = deferred()
    let result = last
    const calls = reads(url => {
      if (url === accountsUrl) return json(inventory(result))
      if (url === accountsUrl + '/' + ref + '/test') return testing.promise
      if (url === accountsUrl + '/' + ref) return json({ account, secret_present: { api_key: true }, values: {} })
      if (url.endsWith(usage)) return json({ uses: [{
        project_id: 1, profile_ref: 'profile:research', profile_display_name: 'Research', credential_ref: ref,
      }] })
    })
    const router = await open()
    const trigger = findButton('Manage Research index', page())
    trigger.element.focus()
    await trigger.trigger('click')
    await flushPromises()
    const frame = drawer().element
    expect(drawer().text()).toContain('Connected')
    expect(drawer().text()).toContain('Connection test failed')
    const check = findButton('Test Account')
    await check.trigger('click')
    await check.trigger('click')
    expect(calls.filter(url => url.endsWith('/test'))).toHaveLength(1)
    expect(check.attributes('aria-busy')).toBe('true')
    result = fresh
    testing.resolve(json({ data: result }))
    await flushPromises()
    expect(drawer().text()).toContain('Connection test passed')
    expect(drawer().text()).not.toContain('Review permissions.')
    await findButton('Edit settings').trigger('click')
    await flushPromises()
    expect(drawer().element).toBe(frame)
    const name = () => drawer().get<HTMLInputElement>('#account-display-name')
    expect(name().element.value).toBe(account.display_name)
    await name().setValue('My draft')
    await findButton('Back').trigger('click')
    expect(drawer().text()).toContain('Tests use the saved settings')
    const link = drawer().get('a[aria-disabled=true]')
    await link.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/accounts')
    await findButton('Resume editing').trigger('click')
    expect(name().element.value).toBe('My draft')
    router.back()
    await flushPromises()
    expect(drawer().text()).toContain('Resume editing')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    await findButton('Discard changes', page()).trigger('click')
    await flushPromises()
    expect(page().find('[role="dialog"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
    expect(calls.filter(url => url === accountsUrl + '/' + ref)).toHaveLength(1)
  })

  it('keeps the current test verdict separate from the last known Account status when refreshing fails', async () => {
    let offline = false
    reads(url => {
      if (url === accountsUrl && offline) return json({ detail: 'Cannot refresh' }, 503)
      if (url === accountsUrl + '/' + ref + '/test') {
        offline = true
        return json({ data: { ...fresh, checked_at: '2026-12-16T03:00:00Z', status: 'passed' } })
      }
    })
    await open()
    await findButton('Manage Research index', page()).trigger('click')
    await findButton('Test Account').trigger('click')
    await flushPromises()
    expect(drawer().text()).toContain('could not be loaded')
    expect(drawer().text()).toContain('Connection test passed')
    expect(drawer().text()).toContain('Connected')
    expect(page().text()).not.toContain('Review permissions.')
    await findButton('Close').trigger('click')
    expect(page().get('[aria-label="Passed · Research index"]').text()).toContain('Passed')
    expect(page().text()).toContain('Showing data from')
  })

  it('warns when editing settings used by more than one project', async () => {
    const shared = { ...account, project_ids: [1, 2] }
    reads(url => {
      if (url === accountsUrl || url === projectUrl) return json({ providers, accounts: [shared] })
      if (url === accountsUrl + '/' + ref) return json({ account: shared, secret_present: { api_key: true }, values: {} })
    })
    await open('/projects/1/connections')
    await findButton('Manage Research index', page()).trigger('click')
    await findButton('Edit settings').trigger('click')
    await flushPromises()
    expect(drawer().text()).toContain('Changes affect every attached project.')
  })

  it('keeps service search outside results, restores the selection and retains the typed draft', async () => {
    reads(() => {})
    await open()
    await findButton('Add Account', page()).trigger('click')
    await flushPromises()
    const frame = drawer().element
    const search = () => drawer().get<HTMLInputElement>('input[type="search"]')
    expect(search().element.closest('.ui-sidepanel__body')).toBeNull()
    expect(document.activeElement).toBe(search().element)
    await search().setValue('API key')
    const fire = () => drawer().get<HTMLButtonElement>('button[data-service="firecrawl"]')
    expect(drawer().find('button[data-service="mail"]').exists()).toBe(false)
    fire().element.focus()
    await fire().trigger('click')
    await flushPromises()
    const name = () => drawer().get<HTMLInputElement>('#account-display-name')
    await name().setValue('Another draft')
    await findButton('Back').trigger('click')
    await flushPromises()
    expect(drawer().element).toBe(frame)
    expect(search().element.value).toBe('API key')
    expect(document.activeElement).toBe(fire().element)
    await fire().trigger('click')
    expect(name().element.value).toBe('Another draft')
    await findButton('Close panel').trigger('click')
    expect(page().text()).toContain('Discard Account changes?')
    await findButton('Keep editing', page()).trigger('click')
    expect(name().element.value).toBe('Another draft')
  })

  it('finishes cold Account initialization before starting profile and project reads, retaining independent retry', async () => {
    const pending = deferred()
    let ready = false
    const requests = reads(url => {
      if (url === accountsUrl && !ready) return pending.promise
    })
    await open('/projects/1/connections')
    expect(requests).toContain(accountsUrl)
    expect(requests).not.toContain(projectUrl)
    expect(requests.some(url => url.includes('communicationProfile.list'))).toBe(false)
    expect(page().find('[role="status"]').exists()).toBe(true)
    expect(findButton('Add connection', page()).attributes('disabled')).toBeDefined()
    expect(page().text()).not.toContain('No services connected')
    pending.resolve(json({ detail: 'Inventory temporarily unavailable' }, 503))
    await flushPromises()
    expect(requests).toContain(projectUrl)
    expect(requests.some(url => url.includes('communicationProfile.list'))).toBe(true)
    expect(page().text()).toContain('Research index')
    expect(page().text()).toContain('Inventory temporarily unavailable')
    ready = true
    await findButton('Retry', page()).trigger('click')
    await flushPromises()
    expect(requests.filter(url => url === accountsUrl)).toHaveLength(2)
    expect(page().text()).not.toContain('Inventory temporarily unavailable')
    expect(findButton('Add connection', page()).attributes('disabled')).toBeUndefined()
  })

  it('retains the accepted inventory with a timestamp through refresh failure and clears refused data', async () => {
    let status = 200
    reads(url => {
      if (url === accountsUrl && status !== 200) return json({ detail: 'Inventory issue' }, status)
    })
    await open()
    status = 503
    await findButton('Refresh', page()).trigger('click')
    await flushPromises()
    expect(page().text()).toContain('Research index')
    expect(page().find('time[datetime]').exists()).toBe(true)
    status = 403
    await findButton('Retry', page()).trigger('click')
    await flushPromises()
    expect(page().text()).not.toContain('Research index')
    expect(findButton('Add Account', page()).attributes('disabled')).toBeDefined()
    status = 200
    await findButton('Retry', page()).trigger('click')
    await flushPromises()
    expect(page().text()).toContain('Research index')
  })
})

describe('Project settings remain scoped to the current project', () => {
  const slack = authConnection({
    revokedAt: null, providerKey: 'slack-bot', credentialRef: 'cred_slack', label: 'Demo Slack',
    authType: 'bot-token', authMethodKey: 'bot-token',
    account: { metadata_json: { team_id: 'T123', team: 'Demo', user_id: 'U_BOT', bot_id: 'B1' } },
  })
  const profile = {
    record_id: 1, project_id: 1, profile_ref: 'profile:demo', key: 'demo', enabled: true,
    identity: { display_name: 'Demo' }, agent_guidance: {}, trigger_policy: {},
    provider_facets: { 'slack-bot': { credential_ref: slack.credential_ref, team_id: 'T123', bot_user_id: 'U_BOT' } },
    access_policy: { allowed_user_refs: ['slack-user:U123'] }, binding_issues: [], binding_status: 'ready',
  }
  function settingsRead(url: string) {
    if (url === accountsUrl || url === projectUrl) return json({
      providers: [...providers, authProvider('slack-bot', 'Slack', 'bot-token', slackBotMethod())],
      accounts: [slack],
    })
    if (url.includes('communicationProfile.list')) return json({ items: [profile] })
  }

  it.each(['Add connection', 'Add Slack bot', 'Configure'])('retires %s when an outstanding project read is denied', async label => {
    const pending = deferred()
    let hold = false
    const requests = reads(url => url === projectUrl && hold ? pending.promise : settingsRead(url))
    await open('/projects/1/connections?section=bots')
    hold = true
    await findButton('Refresh', page()).trigger('click')
    await flushPromises()
    await findButton(label, page()).trigger('click')
    if (label === 'Add connection') {
      await findButton('Create another Account').trigger('click')
      await drawer().get('[data-service=firecrawl]').trigger('click')
      await drawer().get('#account-display-name').setValue('Draft')
    } else {
      await drawer().get('input[placeholder="slack-user:U123"]').setValue('slack-user:U123')
    }
    const form = drawer().get('form')
    pending.resolve(json({ detail: 'Forbidden' }, 403))
    await flushPromises()
    expect(page().find('.ui-sidepanel').exists()).toBe(false)
    await form.trigger('submit')
    await flushPromises()
    expect(requests.some(url => url.includes('communicationProfile.upsert') || url.endsWith('/firecrawl'))).toBe(false)
    hold = false
    await findButton('Refresh', page()).trigger('click')
    await flushPromises()
    expect(page().find('.ui-sidepanel').exists()).toBe(false)
    expect(findButton(label, page()).attributes('disabled')).toBeUndefined()
  })

  it.each([
    ['bots', 'Add Slack bot', 'Save Slack bot', 'communicationProfile.upsert'],
    ['connectivity', 'Set up', 'Save', 'ingressEndpoint.configure'],
  ])('keeps %s failures next to Save and restores an operable opener on discard', async (section, label, save, operation) => {
    const requests = reads(url => url.includes(operation) ? json({ detail: 'Temporary error' }, 503) : settingsRead(url))
    await open('/projects/1/connections?section=' + section)
    const launch = findButton(label, page())
    launch.element.focus()
    await launch.trigger('click')
    const field = drawer().get<HTMLInputElement>(section === 'bots' ? 'input[placeholder="slack-user:U123"]' : 'input[type=url]')
    const value = section === 'bots' ? 'slack-user:U123' : 'https://fixture.invalid'
    await field.setValue(value)
    const submit = findButton(save)
    await submit.trigger('click')
    await flushPromises()
    expect(drawer().get('footer').text()).toContain('Temporary error')
    expect(document.activeElement).toBe(submit.element)
    expect(field.element.value).toBe(value)
    await findButton('Cancel').trigger('click')
    await findButton('Discard changes', page()).trigger('click')
    await flushPromises()
    expect(launch.attributes('disabled')).toBeUndefined()
    expect(document.activeElement).toBe(launch.element)
    await launch.trigger('click')
    expect(drawer().text()).not.toContain('Temporary error')
    expect(requests.filter(url => url.includes(operation))).toHaveLength(1)
  })
})
