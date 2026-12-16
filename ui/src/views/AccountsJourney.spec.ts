import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import AccountsView from './AccountsView.vue'
import ConnectionsView from './ConnectionsView.vue'
import AccountInspector from './accounts/AccountInspector.vue'
import { authConnection, authProvider, interactiveMethod, json } from './connections/connectionsViewTestSupport'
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

  it('retains a single saved OAuth Account after the start fails and keeps the secret out of retries', async () => {
    let saved = false
    const mail = authConnection({ revokedAt: null, credentialRef: 'cred_mail', providerKey: 'mail', authMethodKey: 'oauth2' })
    const navigate = vi.spyOn(window, 'open').mockImplementation(() => null)
    const requests = reads(url => {
      if (url === accountsUrl) return json({ providers, accounts: saved ? [mail] : [] })
      if (url === accountsUrl + '/mail') {
        saved = true
        return json({ data: mail })
      }
      if (url === accountsUrl + '/mail/start') return json({ detail: 'Consent unavailable' }, 503)
    })
    await open()
    await findButton('Add Account', page()).trigger('click')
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
    expect(requests.filter(url => url === accountsUrl + '/mail')).toHaveLength(1)
    expect(requests.filter(url => url === accountsUrl + '/mail/start')).toHaveLength(2)
    expect(requests).not.toContain(accountsUrl + '/cred_mail')
    expect(navigate).not.toHaveBeenCalled()
    for (const [url, init] of vi.mocked(fetch).mock.calls) {
      if (String(url).endsWith('/start')) {
        expect(init?.body).not.toContain('synthetic-key')
        expect(JSON.parse(String(init?.body))).toMatchObject({ credential_ref: 'cred_mail', return_surface: 'accounts' })
      }
    }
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
    const requests = reads(() => {})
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
  })

  it('separates test evidence and account state, protects duplicate checks and retains an edit across Back', async () => {
    const testing = deferred()
    let result = last
    const calls = reads(url => {
      if (url === accountsUrl) return json(inventory(result))
      if (url === accountsUrl + '/' + ref + '/test') return testing.promise
      if (url === accountsUrl + '/' + ref) return json({ account, secret_present: { api_key: true }, values: {} })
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
