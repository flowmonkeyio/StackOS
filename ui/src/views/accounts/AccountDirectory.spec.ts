import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import { withDialogHistory } from '@/lib/dialogHistory'
import AccountsView from '../AccountsView.vue'
import ConnectionsView from '../ConnectionsView.vue'
import { apiKeyMethod, authConnection, authProvider, json } from '../connections/connectionsViewTestSupport'

const originalFetch = globalThis.fetch
const provider = authProvider('firecrawl', 'Firecrawl', 'api-key', apiKeyMethod(), { connection_category: 'Research' })
const providers = [provider, authProvider('linear', 'Linear', 'api-key')]
const projects = ['Studio', 'Private workspace', 'Fieldwork', 'Research'].map((name, index) => ({ id: index + 1, name }))
const globalUrl = '/api/v1/auth/accounts'
const projectUrl = '/api/v1/projects/1/connections/accounts'

function account(id: number, label = 'Research ' + id) {
  return {
    ...authConnection({
      revokedAt: null, credentialRef: 'cred_private_' + id, label,
      account: { display_name: 'Workspace ' + id },
    }),
    credential_id: id,
    project_ids: [1],
  }
}
const issue = {
  ...account(2, 'Testing'),
  last_test: { ok: false, checked_at: '2026-12-14T11:30:00Z', summary: 'Wrong region.', next_action: 'Check settings.' },
}
const linear = { ...account(70, 'Planning'), provider_key: 'linear' }
const page = () => new DOMWrapper(document.body)
const card = () => page().get('section[aria-label="Firecrawl"]')
const switcher = () => card().get<HTMLButtonElement>('button[role=combobox]')
const search = () => page().get<HTMLInputElement>('.inventory input[type=search]')
const options = () => page().findAll('[role=option]')
const statusButton = (label: string) => page().findAll('.status-filters button').find(button => button.text().startsWith(label))!
const button = (label: string) => page().findAll('button').find(node => node.text() === label || node.attributes('aria-label') === label)!
let wrapper: ReturnType<typeof mount>

async function open(
  project: boolean,
  read: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined,
  transitions = false,
) {
  const calls: string[] = []
  globalThis.fetch = vi.fn(async (input, init) => {
    const url = String(input)
    calls.push(url)
    const result = read(url, init)
    if (result) return result
    if (url.startsWith('/api/v1/projects?')) return json({ items: projects, next_cursor: null, total_estimate: projects.length })
    if (url.includes('accountUsage')) return json({ uses: [] })
    if (url.includes('ingressEndpoint.status')) return json({ routes: [] })
    return json({ items: [] })
  }) as typeof fetch
  const router = createRouter({
    history: withDialogHistory(createMemoryHistory()),
    routes: [{ path: '/accounts', component: AccountsView }, { path: '/projects/:id/connections', component: ConnectionsView }],
  })
  await router.push(project ? '/projects/1/connections' : '/accounts')
  wrapper = mount({ template: '<RouterView :key="$route.path"/>' }, {
    attachTo: document.body,
    global: { plugins: [router], stubs: transitions ? { transition: false } : {} },
  })
  await flushPromises()
  return { calls, router }
}

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => {
  wrapper?.unmount()
  document.body.replaceChildren()
  globalThis.fetch = originalFetch
  vi.restoreAllMocks()
})

describe.each([false, true])('Service directory, project scope %s', project => {
  it('shows two Telegram accounts immediately and keeps the chosen identity on the card', async () => {
    const methods = [
      { key: 'tdlib-user-session', label: 'User account', config: { account_kind: 'user' } },
      { key: 'tdlib-bot-token', label: 'Bot', config: { account_kind: 'bot' } },
    ]
    const telegram = authProvider('telegram', 'Telegram', 'tdlib', methods)
    const accounts = methods.map(({ key }, i) => ({
      ...account(i + 1, i ? 'Telegram - Northshore - Bot' : 'Telegram - @Avery_Northshore'),
      provider_key: telegram.key, auth_method_key: key, auth_type: key,
      account: { display_name: i ? '@northshore_bot' : '@Avery_Northshore' },
    }))
    const { calls } = await open(project, url =>
      url === globalUrl || url === projectUrl ? json({ providers: [telegram], accounts }) : undefined)
    const before = calls.slice()
    const trigger = page().get<HTMLButtonElement>('section[aria-label="Telegram"] button[role=combobox]')
    expect(trigger.attributes('title')).toBeUndefined()
    expect(trigger.get('.service-title').text()).toBe('Telegram')
    expect(trigger.get('.service-meta').text()).toContain('2 accounts')
    expect(page().get('.identity').text().match(/@Avery_Northshore/g)).toHaveLength(1)
    trigger.element.focus()
    await trigger.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(page().find('.ui-select__search').exists()).toBe(false)
    expect(options()).toHaveLength(2)
    expect(document.activeElement).toBe(trigger.element)
    const [user, bot] = options()
    expect(user!.attributes('aria-selected')).toBe('true')
    expect(user!.text().match(/@Avery_Northshore/g)).toHaveLength(1)
    expect(user!.get('.choice-details').text()).toBe('User account')
    expect(bot!.get('.choice-details').text()).toBe('@northshore_bot')
    expect(user!.get('.sr-only').text()).toBe('Connected · Untested')
    expect(page().get('[role=listbox]').html()).not.toContain('cred_private_')
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    expect(trigger.attributes('aria-activedescendant')).toBe(bot!.attributes('id'))
    await trigger.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(document.activeElement).toBe(trigger.element)
    expect(options()).toHaveLength(0)
    expect(page().get('.account-name').text()).toBe(accounts[1]!.display_name)
    expect(page().get('.identity').text()).toContain('@northshore_bot')
    expect(page().get('.method').findAll('span').map(part => part.text())).toEqual(['Bot', '@northshore_bot'])
    expect(page().get('.status').text()).toContain('Connected')
    expect(page().get('.check-result').text()).toContain('Untested')
    expect(page().get('button[aria-label^="Manage "]').attributes('aria-label')).toBe('Manage ' + accounts[1]!.display_name)
    await trigger.trigger('click')
    await trigger.trigger('keydown', { key: 'Escape' })
    expect(options()).toHaveLength(0)
    expect(document.activeElement).toBe(trigger.element)
    expect(calls).toEqual(before)
  })

  it('keeps the displayed account when another account first needs attention on refresh', async () => {
    const alpha = account(1, 'Alpha')
    const beta = account(2, 'Beta')
    let warning = false
    await open(project, url => {
      if (url === globalUrl || url === projectUrl)
        return json({ providers, accounts: [alpha, warning ? { ...beta, last_test: issue.last_test } : beta] })
    })
    expect(card().get('.account-name').text()).toBe('Alpha')
    warning = true
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(card().get('.account-name').text()).toBe('Alpha')
    expect(switcher().attributes('aria-label')).toContain('1 other account needs attention')
    await switcher().trigger('click')
    expect(page().get('[role=option][aria-selected=true] .choice-name').text()).toBe('Alpha')
    expect(options().find(option => option.text().includes('Beta'))!.text()).toContain('Needs attention')
  })

  it.each(['search', 'status', 'combined'])('keeps a %s match through refresh when a sibling gains a warning', async filter => {
    const alpha = { ...account(1, 'Alpha'), last_test: priorPass }
    const beta = account(2, 'Desk Beta')
    const gamma = account(3, 'Desk Gamma')
    let warning = false
    const { calls } = await open(project, url => {
      if (url === globalUrl || url === projectUrl) return json({
        providers, accounts: [alpha, beta, warning ? { ...gamma, setup_required: true } : gamma, linear],
      })
    })
    const active = () => card().get('.account-name').text()
    expect(active()).toBe('Alpha')
    if (filter === 'combined') {
      await button('Service category').trigger('click')
      await options().find(option => option.text() === 'Research')!.trigger('click')
      expect(page().find('section[aria-label=Linear]').exists()).toBe(false)
    }
    if (filter !== 'status') await search().setValue('Desk')
    if (filter !== 'search') await statusButton('Untested').trigger('click')
    expect(active()).toBe('Desk Beta')
    warning = true
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(active()).toBe('Desk Beta')
    expect(switcher().attributes('aria-label')).toContain('1 other account needs attention')
    expect(card().get('.actions button[aria-label^="Manage "]').attributes('aria-label')).toBe('Manage Desk Beta')
    if (filter !== 'status') await search().setValue('')
    if (filter !== 'search') await statusButton('All accounts').trigger('click')
    expect(active()).toBe('Alpha')
    expect(calls.some(url => url.endsWith('/test'))).toBe(false)
  })

  it.each([false, true])('does not jump to a newly matching preference on refresh (explicit %s)', async explicit => {
    const alpha = account(1, 'Alpha')
    const beta = account(2, 'Desk Beta')
    const gamma = account(3, 'Desk Gamma')
    let accounts = [alpha, beta, gamma]
    await open(project, url => url === globalUrl || url === projectUrl ? json({ providers, accounts }) : undefined)
    const active = () => card().get('.account-name').text()
    const choose = async (name: string) => {
      await switcher().trigger('click')
      await options().find(option => option.get('.choice-name').text() === name)!.trigger('click')
      await flushPromises()
    }
    if (explicit) await choose('Alpha')
    await search().setValue('Desk')
    expect(active()).toBe('Desk Beta')
    accounts = [{ ...alpha, display_name: 'Desk Alpha' }, beta, gamma]
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(active()).toBe('Desk Beta')
    if (explicit) await choose('Desk Alpha')
    else await search().setValue('')
    expect(active()).toBe('Desk Alpha')
    await search().setValue('Gamma')
    expect(active()).toBe('Desk Gamma')
    await search().setValue('')
    expect(active()).toBe('Desk Alpha')
  })

  it.each(['no matches', 'empty inventory', 'access loss'])('retires a filtered match after %s', async loss => {
    const alpha = account(1, 'Alpha')
    const beta = account(2, 'Desk Beta')
    const gamma = account(3, 'Desk Gamma')
    let state = 'initial'
    await open(project, url => {
      if (url !== globalUrl && url !== projectUrl) return
      if (state === 'access loss') return json({ detail: 'Unavailable' }, 403)
      const accounts = state === 'no matches' ? [alpha] : state === 'empty inventory' ? [] :
        [alpha, beta, { ...gamma, setup_required: state === 'restored' }]
      return json({ providers, accounts })
    })
    await search().setValue('Desk')
    expect(card().get('.account-name').text()).toBe('Desk Beta')
    state = loss
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(page().find('.account-name').exists()).toBe(false)
    state = 'restored'
    await button(loss === 'access loss' ? 'Retry' : 'Refresh').trigger('click')
    await flushPromises()
    expect(card().get('.account-name').text()).toBe('Desk Gamma')
  })

  it('offers search at six matches and direct choices at five in the same service', async () => {
    const accounts = Array.from({ length: 6 }, (_, i) => account(i + 1, i ? 'Desk ' + i : 'Studio'))
    await open(project, url => url === globalUrl || url === projectUrl ? json({ providers, accounts }) : undefined)
    await switcher().trigger('click')
    const query = page().get<HTMLInputElement>('input[aria-label="Search options"]')
    expect(query.attributes('placeholder')).toBe('Search accounts')
    await query.setValue('cred_private')
    expect(options()).toHaveLength(0)
    await query.setValue('Untested')
    expect(options()).toHaveLength(6)
    await query.trigger('keydown', { key: 'Escape' })
    await search().setValue('Desk')
    await switcher().trigger('click')
    expect(options()).toHaveLength(5)
    expect(page().find('.ui-select__search').exists()).toBe(false)
  })

  it.each([
    [3, 'prepend'], [3, 'retire'], [3, 'reverse'],
    [6, 'prepend'], [6, 'retire'], [6, 'reverse'], [6, 'search match'],
  ] as const)('keeps Enter bound to the highlighted account across a %i-choice refresh with %s', async (size, change) => {
    const team = (id: number) => account(id, 'Team ' + id)
    const accounts = Array.from({ length: size }, (_, i) => team(i + 2))
    let finish!: (response: Response) => void
    const pending = new Promise<Response>(resolve => { finish = resolve })
    let hold = false
    const { calls } = await open(project, url => {
      if (hold && url === (project ? projectUrl : globalUrl)) return pending
      if (url === globalUrl || url === projectUrl) return json({ providers, accounts })
    })
    await switcher().trigger('click')
    await options().find(option => option.text().includes('Team 2'))!.trigger('click')
    hold = true
    button('Refresh').element.focus()
    await button('Refresh').trigger('click')
    await flushPromises()
    switcher().element.focus()
    await switcher().trigger('keydown', { key: 'Enter' })
    await flushPromises()
    const control = size > 5 ? page().get('.ui-select__search input') : switcher()
    if (change === 'search match') await control.setValue('Workspace 3')
    else await control.trigger('keydown', { key: 'ArrowDown' })
    const highlighted = () => document.getElementById(control.attributes('aria-activedescendant') ?? '')?.querySelector('.choice-name')
    expect(highlighted()?.textContent).toBe('Team 3')
    const updated = accounts.slice()
    if (change === 'reverse') updated.reverse()
    if (change === 'retire') updated.splice(1, 1, team(9))
    if (change === 'prepend') updated.splice(-1, 1, team(1))
    if (change === 'search match') {
      updated[1] = { ...team(3), account: team(4).account }
      updated[2] = { ...team(4), account: team(3).account }
    }
    const reads = calls.length
    finish(json({ providers, accounts: updated }))
    await flushPromises()
    expect(card().get('.account-name').text()).toBe('Team 2')
    if (change === 'reverse') {
      // Reversing the response leaves the directory's sorted order intact.
      expect(document.activeElement).toBe(control.element)
      expect(highlighted()?.textContent).toBe('Team 3')
      await control.trigger('keydown', { key: 'Enter' })
      expect(card().get('.account-name').text()).toBe('Team 3')
    } else {
      expect(page().find('.ui-select__menu').exists()).toBe(false)
      expect(document.activeElement).toBe(switcher().element)
      await switcher().trigger('keydown', { key: 'Enter' })
      expect(page().get('[role=option][aria-selected=true] .choice-name').text()).toBe('Team 2')
    }
    expect(calls).toHaveLength(reads)
  })

  it.each([
    [6, 5, 'search'], [5, 6, 'list'], [6, 1, 'search'], [6, 0, 'search'], [5, 0, 'list'],
    [6, 6, 'search'], [5, 5, 'list'], [6, 5, 'outside'], [6, 5, 'closed'],
  ] as const)('preserves focus when a refresh changes %i choices to %i with focus on %s', async (before, after, focus) => {
    const records = (size: number) => [...Array.from({ length: size }, (_, i) => account(i + 1)), linear]
    let finish!: (response: Response) => void
    const pending = new Promise<Response>(resolve => { finish = resolve })
    let hold = false
    await open(project, url => {
      if (hold && url === (project ? projectUrl : globalUrl)) return pending
      if (url === globalUrl || url === projectUrl) return json({ providers, accounts: records(before) })
    })
    hold = true
    button('Refresh').element.focus()
    await button('Refresh').trigger('click')
    await flushPromises()
    switcher().element.focus()
    if (focus !== 'closed') {
      await switcher().trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(options()).toHaveLength(before)
      if (before > 5) {
        const query = page().get<HTMLInputElement>('.ui-select__search input')
        expect(document.activeElement).toBe(query.element)
        await query.setValue('Workspace 6')
        expect(options()).toHaveLength(1)
      }
      if (focus === 'outside') {
        await search().trigger('pointerdown')
        search().element.focus()
      }
    }
    const previous = document.activeElement
    finish(json({ providers, accounts: records(after) }))
    await flushPromises()
    if (before === after) {
      expect(document.activeElement).toBe(previous)
      expect(options()).toHaveLength(before > 5 ? 1 : before)
      return
    }
    expect(page().find('.ui-select__menu').exists()).toBe(false)
    if (focus === 'outside') {
      expect(document.activeElement).toBe(search().element)
    } else if (after > 1) {
      expect(document.activeElement === switcher().element, document.activeElement?.tagName).toBe(true)
      await switcher().trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(options()).toHaveLength(after)
      expect(page().find('.ui-select__search').exists()).toBe(after > 5)
    } else {
      const expected = after ? card().get('h3').element : page().get('section[aria-label=Linear] h3').element
      expect(document.activeElement === expected, document.activeElement?.tagName).toBe(true)
    }
  })

  it('finds one disambiguated display name and ignores fragments of hidden references', async () => {
    const accounts = Array.from({ length: 20 }, (_, i) => ({
      ...account(i + 1, 'Shared'), credential_ref: 'cred_90185_' + i,
    }))
    await open(project, url => url === globalUrl || url === projectUrl ? json({ providers, accounts }) : undefined)
    await search().setValue('Shared · 2')
    expect(card().get('.account-name').text()).toBe('Shared · 2')
    expect(card().text()).toContain('Workspace 2')
    expect(statusButton('All accounts').text()).toMatch(/1$/)
    expect(card().find('button[role=combobox]').exists()).toBe(false)
    await search().setValue('90185')
    expect(page().find('.account-row').exists()).toBe(false)
    await search().setValue('cred_90185_1')
    expect(card().get('.account-name').text()).toBe('Shared · 2')
    expect(card().find('button[role=combobox]').exists()).toBe(false)
  })

  it('switches within a large service without writes, disambiguates identical names and restores focus', async () => {
    const accounts = [issue, ...Array.from({ length: 55 }, (_, i) => account(i + 3, 'Team')), linear]
    const { calls } = await open(project, url => {
      if (url === globalUrl || url === projectUrl) return json({ providers, accounts })
    })
    expect(page().findAll('.service-grid > .provider')).toHaveLength(2)
    expect(page().findAll('.account-row')).toHaveLength(2)
    expect(page().get('section[aria-label=Linear]').find('[role=combobox]').exists()).toBe(false)
    expect(card().get('.account-name').text()).toBe('Testing')
    expect(card().text()).toContain('Wrong region.')
    expect(switcher().text()).toContain('56 accounts')
    const before = calls.slice()
    switcher().element.focus()
    await switcher().trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(options()).toHaveLength(56)
    expect(options().filter(option => option.attributes('aria-selected') === 'true')).toHaveLength(1)
    expect(new Set(options().map(node => node.text())).size).toBe(56)
    expect(page().get('.inventory').html()).not.toContain('cred_private_')
    expect(page().get('[role=listbox]').html()).not.toContain('cred_private_')
    const query = page().get<HTMLInputElement>('input[aria-label="Search options"]')
    expect(document.activeElement).toBe(query.element)
    await query.setValue('Workspace 53')
    expect(options()).toHaveLength(1)
    expect(options()[0]!.text()).toContain('API key')
    await query.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(document.activeElement).toBe(switcher().element)
    expect(card().text()).toContain('Workspace 53')
    expect(card().text()).not.toContain('Wrong region.')
    expect(card().text()).toContain('1 other')
    await switcher().trigger('click')
    await flushPromises()
    expect(page().get('[aria-selected=true][role=option]').text()).toContain('Workspace 53')
    await page().get('input[aria-label="Search options"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(document.activeElement).toBe(switcher().element)
    expect(calls).toEqual(before)
    const manage = card().get<HTMLButtonElement>('button[aria-label^="Manage "]')
    manage.element.focus()
    await manage.trigger('click')
    await flushPromises()
    expect(page().get('.ui-sidepanel').text()).toContain('Workspace 53')
    await button('Close').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(manage.element)
    expect(card().find('button[aria-label^="Test "]').exists()).toBe(!project)
    await button(project ? 'Add Firecrawl connection' : 'Add another Firecrawl Account').trigger('click')
    await flushPromises()
    if (project) await button('Create another Account').trigger('click')
    expect(page().get('.ui-sidepanel').text()).toContain('Firecrawl')
  })

  it('searches the entire directory and retains explicit choices through failed reads, filters and reorder', async () => {
    let accounts = [account(1), issue, account(3), linear]
    let status = 200
    await open(project, url => {
      if (url === globalUrl || url === projectUrl)
        return json(status === 200 ? { providers, accounts } : { detail: 'Cannot read inventory' }, status)
    })
    await switcher().trigger('click')
    await options().find(option => option.text().includes('Workspace 3'))!.trigger('click')
    await search().setValue('Workspace 1')
    expect(card().text()).toContain('Workspace 1')
    expect(card().find('button[role=combobox]').exists()).toBe(false)
    expect(statusButton('All accounts').text()).toMatch(/1$/)
    expect(page().get('.summary').text()).toContain('1 of 4 Accounts · 1 of 2 services')
    await search().setValue('')
    expect(card().text()).toContain('Workspace 3')
    await statusButton('Needs attention').trigger('click')
    expect(card().text()).toContain('Testing')
    await statusButton('All accounts').trigger('click')
    expect(card().text()).toContain('Workspace 3')
    status = 503
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(page().text()).toContain('Showing data from')
    expect(card().text()).toContain('Workspace 3')
    status = 200
    accounts.reverse()
    await button('Retry').trigger('click')
    await flushPromises()
    expect(card().text()).toContain('Workspace 3')
    accounts = [account(1), issue]
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(card().text()).toContain('Testing')
    expect(card().text()).not.toContain('Workspace 3')
    status = 403
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(page().find('.service-grid').exists()).toBe(false)
    expect(page().find('[role="option"]').exists()).toBe(false)
  })
})

it.each(['webhook', 'binding'])('matches global %s repair warnings in the picker and attention filter', async kind => {
  const slack = authProvider('slack-bot', 'Slack', 'oauth2')
  const used = { ...account(11, 'Operations'), provider_key: slack.key }
  const spare = { ...account(12, 'Spare'), provider_key: slack.key }
  const usage = {
    project_id: 1, profile_ref: 'operator', profile_display_name: 'Operator Slack',
    profile_enabled: true, binding_state: kind === 'binding' ? 'disabled' : 'ready',
    attention_required: kind === 'webhook', credential_ref: used.credential_ref,
  }
  await open(false, url => {
    if (url === globalUrl) return json({ providers: [slack], accounts: [spare, used] })
    if (url.includes('accountUsage')) return json({ uses: [
      usage, { ...usage, profile_ref: 'second' },
      { ...usage, credential_ref: spare.credential_ref, profile_enabled: false, attention_required: false },
    ] })
  })
  const picker = page().get('.provider button[role=combobox]')
  await picker.trigger('click')
  expect(options().find(option => option.text().includes('Operations'))!.text()).toContain('Needs attention')
  await options().find(option => option.text().includes('Spare'))!.trigger('click')
  expect(picker.attributes('aria-label')).toContain('1 other account needs attention')
  expect(statusButton('Needs attention').text()).toMatch(/1$/)
  await statusButton('Needs attention').trigger('click')
  expect(page().get('.account-name').text()).toBe('Operations')
  expect(page().get('.account-row').text()).toContain(kind === 'webhook' ? 'Review connectivity' : 'Repair profile')
  expect(page().find('.provider button[role=combobox]').exists()).toBe(false)
  await search().setValue('Spare')
  expect(statusButton('Needs attention').text()).toMatch(/0$/)
})

it.each(['passed', 'failed', 'network error', 'failed refresh', 'older refresh'])('keeps one inspectable verdict through a pending test and %s', async outcome => {
  let finish!: (response: Response) => void
  const pending = new Promise<Response>(resolve => { finish = resolve })
  // The client clock may lag the provider's last recorded test.
  const previous = {
    ...issue.last_test, ok: true, summary: 'Previous check.', next_action: '',
    checked_at: outcome === 'network error' ? '2099-01-01T00:00:00Z' : issue.last_test.checked_at,
  }
  const ok = outcome === 'passed' || outcome === 'failed refresh'
  const result = {
    credential_ref: issue.credential_ref, provider_key: issue.provider_key, ok,
    summary: ok ? 'Account verified.' : 'Wrong region.', next_action: ok ? '' : 'Select a different region.',
    checked_at: '2026-12-15T12:00:00Z',
  }
  let tested = false
  let newer = false
  const { calls } = await open(false, url => {
    if (url.endsWith('/test')) {
      tested = true
      return pending
    }
    if (url === globalUrl) {
      if (tested && outcome === 'failed refresh') return json({ detail: 'Readback unavailable.' }, 503)
      const last_test = newer ? { ...previous, checked_at: '2099-01-02T00:00:00Z', summary: 'Checked again.' }
        : tested && outcome !== 'older refresh' ? result : previous
      return json({ providers, accounts: [{ ...issue, last_test, last_tested_at: last_test.checked_at }, account(3, 'Workshop'), linear] })
    }
  })
  const test = button('Test Testing')
  const manage = button('Manage Testing')
  const verdict = card().get<HTMLButtonElement>('.check-result button')
  const status = () => card().get('.check-result [role=status]').text()
  const stable = () => {
    expect(card().find('.row-hint, .ui-callout').exists()).toBe(false)
    expect(card().get('.check-result button').element).toBe(verdict.element)
    expect(button('Test Testing').element).toBe(test.element)
    expect(button('Manage Testing').element).toBe(manage.element)
    expect(card().get('.status').text()).toContain('Connected')
  }
  expect(verdict.text()).toContain('Passed')
  await test.trigger('click')
  expect(verdict.text()).toContain('Checking')
  expect(card().text()).not.toContain('Passed')
  expect(status()).toContain('Checking')
  stable()
  const interrupted = outcome === 'network error'
  finish(interrupted ? json({ detail: 'Test unavailable.' }, 503) : json({ data: result }))
  await flushPromises()
  const expected = interrupted ? 'Error' : ok ? 'Passed' : 'Failed'
  expect(verdict.text()).toContain(expected)
  expect(status()).toContain(expected)
  expect(card().text()).not.toContain('Previous check.')
  stable()
  if (outcome === 'failed refresh') {
    expect(page().get('.ui-page-header').text()).toContain('Showing data from')
    await button('Stale data').trigger('click')
    expect(page().get('.ui-popover__panel').text()).toContain('Readback unavailable.')
    await button('Stale data').trigger('click')
  }
  verdict.element.focus()
  await verdict.trigger('click')
  await flushPromises()
  const diagnostic = page().get('.ui-sidepanel .result').text()
  expect(diagnostic).toContain(interrupted ? 'Test unavailable.' : result.summary)
  if (!interrupted && !ok) expect(diagnostic).toContain(result.next_action)
  if (!ok) expect(diagnostic).not.toContain('Connection test passed')
  await button('Close').trigger('click')
  await flushPromises()
  expect(document.activeElement).toBe(verdict.element)
  await switcher().trigger('click')
  const selected = page().get('[role=option][aria-selected=true]')
  expect(selected.text()).toContain('Test ' + expected.toLowerCase())
  if (!interrupted && !ok) expect(statusButton('Needs attention').text()).toMatch(/1$/)
  if (interrupted || outcome === 'older refresh') {
    await switcher().trigger('keydown', { key: 'Escape' })
    newer = true
    await button('Refresh').trigger('click')
    await flushPromises()
    expect(verdict.text()).toContain('Passed')
    expect(status()).toContain('Checked again.')
    expect(statusButton('Needs attention').text()).toMatch(/0$/)
  }
  expect(calls.filter(url => url.endsWith('/test'))).toEqual([globalUrl + '/cred_private_2/test'])
})

const priorPass = { ...issue.last_test, ok: true, summary: 'Previously checked.', next_action: '' }
const rejection = {
  ...issue.last_test, checked_at: '2026-12-15T12:00:00Z',
  credential_ref: issue.credential_ref, provider_key: issue.provider_key,
}

it.each([
  ['Failed', 'back'], ['Failed', 'error'], ['Error', 'back'], ['Error', 'error'],
])('keeps the %s result through settings %s without saving', async (verdict, action) => {
  const row = { ...issue, last_test: priorPass }
  const target = globalUrl + '/' + row.credential_ref
  const { calls } = await open(false, url => {
    if (url === globalUrl) return json({ providers, accounts: [row] })
    if (url === target + '/test') return verdict === 'Failed' ? json({ data: rejection }) : json({ detail: 'Offline.' }, 503)
    if (url === target) return action === 'back'
      ? json({ account: row, secret_present: { api_key: true }, values: {} })
      : json({ detail: 'Settings unavailable.' }, 503)
  })
  await button('Test Testing').trigger('click')
  await flushPromises()
  await button('Manage Testing').trigger('click')
  await flushPromises()
  await page().get('[data-edit-account]').trigger('click')
  await flushPromises()
  if (action === 'back') {
    expect(page().get<HTMLInputElement>('#account-display-name').element.value).toBe('Testing')
    await page().get('[data-back]').trigger('click')
    await flushPromises()
  } else expect(page().get('.ui-sidepanel').text()).toContain('Settings unavailable.')
  expect(card().get('.check-result button').text()).toBe(verdict)
  expect(page().get('.ui-sidepanel .result').text()).toContain(verdict === 'Failed' ? rejection.summary : 'Offline.')
  expect(calls.filter(url => url.startsWith(target))).toEqual([target + '/test', target])
})

it.each(['mismatch', 'unavailable'])('keeps a Telegram authorization notice in Manage after a test (%s)', async failure => {
  const method = {
    key: 'tdlib-user-session', label: 'User account', auth_type: 'tdlib-user-session',
    config: { native_authorization: true, account_kind: 'user' }, fields: [],
  }
  const telegram = authProvider('telegram', 'Telegram', 'tdlib', [method])
  const row = { ...issue, provider_key: telegram.key, auth_method_key: method.key, auth_type: method.auth_type }
  const target = globalUrl + '/' + row.credential_ref
  const diagnostic = failure === 'mismatch' ? 'Refresh this Account to check authorization.' : 'Authorization unavailable.'
  const { calls } = await open(false, url => {
    if (url === globalUrl) return json({ providers: [telegram], accounts: [row] })
    if (url === target) return json({ account: row, secret_present: {}, values: {} })
    if (url === target + '/authorization') return failure === 'mismatch'
      ? json({ credential_ref: 'another', provider_key: 'telegram' }) : json({ detail: diagnostic }, 503)
    if (url === target + '/test') return json({ detail: 'Test interrupted.' }, 503)
  })
  const manage = button('Manage Testing')
  await manage.trigger('click')
  await flushPromises()
  await page().get('[data-edit-account]').trigger('click')
  await flushPromises()
  await button('Back').trigger('click')
  await flushPromises()
  await button('Close').trigger('click')
  await flushPromises()
  const notice = () => {
    expect(page().find('.account-row .ui-callout').exists()).toBe(false)
    expect(manage.attributes('aria-label')).toBe('Manage Testing')
    expect(manage.find('.text-danger-fg').exists()).toBe(true)
    expect(document.getElementById(manage.attributes('aria-describedby')!)?.textContent).toContain(diagnostic)
  }
  notice()
  await button('Test Testing').trigger('click')
  await flushPromises()
  notice()
  await manage.trigger('click')
  await flushPromises()
  expect(page().get('.ui-sidepanel .result').text()).toContain('Test interrupted.')
  expect(page().get('.ui-sidepanel .ui-callout').text()).toContain(diagnostic)
  expect(calls.filter(url => url.startsWith(target))).toEqual([target, target + '/authorization', target + '/test'])
})

it.each([true, false])('keeps the last confirmed rejection through an interrupted retry and catch-up read (missing test %s)', async missing => {
  let saved = missing ? null : priorPass
  let posts = 0
  await open(false, url => {
    if (url === globalUrl) return json({ providers, accounts: [{ ...issue, last_test: saved }, account(3, 'Workshop')] })
    if (url.endsWith('/test')) return ++posts === 1 ? json({ data: rejection }) : json({ detail: 'Offline.' }, 503)
  })
  const click = async (label: string) => {
    await button(label).trigger('click')
    await flushPromises()
  }
  await click('Test Testing')
  expect(card().get('.check-result button').text()).toBe('Failed')
  await click('Test Testing')
  for (const state of ['stale', 'caught up']) {
    if (state === 'caught up') {
      saved = rejection
      await click('Refresh')
    }
    expect(card().get('.check-result button').text()).toBe('Error')
    expect(statusButton('Needs attention').text()).toMatch(/1$/)
    expect(statusButton('Untested').text()).toMatch(/1$/)
  }
  await click('Manage Testing')
  expect(page().get('.ui-sidepanel .result').text()).toContain('Offline.')
  expect(page().get('.ui-sidepanel .result').text()).toContain(rejection.next_action)
  await click('Close')
  saved = { ...priorPass, checked_at: '2026-12-16T12:00:00Z' }
  await click('Refresh')
  expect(card().get('.check-result button').text()).toBe('Passed')
  expect(statusButton('Needs attention').text()).toMatch(/0$/)
  expect(posts).toBe(2)
})

it.each(['same service', 'removed service', 'moved'])('retires the old Test control on readback with %s', async outcome => {
  const remaining = outcome === 'removed service' ? linear : account(3, 'Other')
  let removed = false
  const { calls } = await open(false, url => {
    if (url === globalUrl) return json({ providers, accounts: removed ? [remaining] : [issue, remaining] })
    if (url.endsWith('/test')) {
      removed = true
      return json({ data: { ok: true, credential_ref: issue.credential_ref, provider_key: issue.provider_key } })
    }
  })
  const original = button('Test Testing')
  original.element.focus()
  await original.trigger('click')
  original.element.blur()
  if (outcome === 'moved') search().element.focus()
  await flushPromises()
  expect(calls.filter(url => url.endsWith('/test'))).toEqual([globalUrl + '/' + issue.credential_ref + '/test'])
  expect(page().get('.account-name').text()).toBe(remaining.display_name)
  expect(original.element.isConnected).toBe(false)
  expect(document.activeElement).toBe(outcome === 'same service' ? card().get('h3').element : search().element)
})

it.each([
  { action: 'Detach', sameService: true, transitions: false },
  { action: 'Detach', sameService: true, transitions: true },
  { action: 'Detach', sameService: false, transitions: true },
  { action: 'Revoke', sameService: true, transitions: true },
  { action: 'Revoke', sameService: false, transitions: true },
])('restores focus after $action with same service $sameService and transitions $transitions', async ({ action, sameService, transitions }) => {
  let removed = false
  const project = action === 'Detach'
  const other = sameService ? account(3, 'Other') : linear
  const target = project ? projectUrl + '/' + issue.credential_ref : globalUrl + '/' + issue.credential_ref + '/revoke'
  const { calls } = await open(project, (url, init) => {
    if (url === globalUrl) {
      const original = { ...issue, project_ids: project && !removed ? [1] : [] }
      return json({ providers, accounts: !project && removed ? [other] : [original, other] })
    }
    if (url === projectUrl) return json({ providers, accounts: removed ? [other] : [issue, other], project_id: 1 })
    if (url === target && init?.method === (project ? 'DELETE' : 'POST')) {
      removed = true
      return json({ data: project ? { ...issue, project_ids: [] }
        : { credential_ref: issue.credential_ref, status: 'revoked', revoked_at: '2026-12-16T00:00:00Z' } })
    }
  }, transitions)
  const original = button('Manage Testing')
  original.element.focus()
  await original.trigger('click')
  await flushPromises()
  await page().get('[role=dialog] summary').trigger('click')
  await button(project ? 'Detach' : 'Revoke Account').trigger('click')
  await flushPromises()
  const confirm = page().get('.ui-dialog').findAll('button').find(node => node.text() === action + ' Account')!
  confirm.element.focus()
  await confirm.trigger('click')
  await flushPromises()
  expect(calls.filter(url => url === target)).toHaveLength(1)
  expect(page().get('.account-name').text()).toBe(other.display_name)
  expect(original.element.isConnected).toBe(false)
  if (transitions) expect(page().findAll('[aria-hidden="true"] > [role=dialog][inert]')).toHaveLength(2)
  expect(document.activeElement).toBe(sameService ? card().get('h3').element : search().element)
})

it.each(['cold', 'stale', 'moved'])('restores global %s Retry focus without overriding a new selection', async source => {
  let release!: (response: Response) => void
  const delayed = new Promise<Response>(resolve => { release = resolve })
  let failed = source === 'cold'
  let hold = false
  const inventory = { providers, accounts: [account(1), account(2)] }
  await open(false, url => {
    if (url === globalUrl) return hold ? delayed : failed ? json({ detail: 'Unavailable' }, 503) : json(inventory)
  })
  if (!failed) {
    await search().setValue('Workspace 2')
    failed = true
    await button('Refresh').trigger('click')
    await flushPromises()
  }
  button('Retry').element.focus()
  await button('Retry').trigger('click')
  if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur()
  await flushPromises()
  expect(document.activeElement).toBe(button('Retry').element)
  hold = true
  await button('Retry').trigger('click')
  if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur()
  if (source === 'moved') button('Add Account').element.focus()
  release(json(inventory))
  await flushPromises()
  expect(document.activeElement).toBe(source === 'moved' ? button('Add Account').element : search().element)
  if (source !== 'cold') expect(search().element.value).toBe('Workspace 2')
})

it('reveals the newly saved Account and releases it on the next explicit choice', async () => {
  let saved = false
  const created = account(3, 'New team')
  const { calls } = await open(false, url => {
    if (url === globalUrl) return json({ providers, accounts: saved ? [issue, created] : [issue] })
    if (url === globalUrl + '/firecrawl') {
      saved = true
      return json({ data: created })
    }
    if (url.endsWith('/test')) return json({ data: { ...created, ok: true, summary: 'Verified.' } })
  })
  await button('Add another Firecrawl Account').trigger('click')
  await flushPromises()
  await page().get('#account-display-name').setValue('New team')
  await page().get('input[type=password]').setValue('synthetic-key')
  await button('Save and verify').trigger('click')
  await flushPromises()
  expect(calls.filter(url => url.endsWith('/test'))).toEqual([globalUrl + '/cred_private_3/test'])
  await button('Close').trigger('click')
  await flushPromises()
  expect(card().get('.account-name').text()).toBe('New team')
  expect(button('Manage New team').attributes('aria-describedby')).toBeTruthy()
  await button('Test New team').trigger('click')
  await flushPromises()
  expect(card().get('.check-result button').text()).toBe('Passed')
  expect(button('Manage New team').attributes('aria-describedby')).toBeUndefined()
  await switcher().trigger('click')
  await options().find(option => option.text().includes('Testing'))!.trigger('click')
  expect(card().get('.account-name').text()).toBe('Testing')
  await button('Refresh').trigger('click')
  await flushPromises()
  expect(card().get('.account-name').text()).toBe('Testing')
})

it('pins only the tested Account, locks the switcher during the write and permits an immediate change afterward', async () => {
  const second = { ...issue, ...account(3, 'Other') }
  let selected = issue
  let finish!: (response: Response) => void
  const pending = new Promise<Response>(resolve => { finish = resolve })
  const { calls } = await open(false, url => {
    if (url === globalUrl) return json({ providers, accounts: [selected, second] })
    if (url.endsWith('/test')) return pending
  })
  await statusButton('Needs attention').trigger('click')
  await switcher().trigger('click')
  await options().find(option => option.text().includes('Testing'))!.trigger('click')
  const test = button('Test Testing')
  test.element.focus()
  await test.trigger('click')
  test.element.blur()
  await flushPromises()
  expect(switcher().element.disabled).toBe(true)
  expect(calls.filter(url => url.endsWith('/test'))).toEqual([globalUrl + '/cred_private_2/test'])
  selected = { ...issue, last_test: { ...issue.last_test, ok: true, summary: 'Checked.', next_action: '' } }
  finish(json({ data: { ...selected.last_test, credential_ref: selected.credential_ref, provider_key: selected.provider_key } }))
  await flushPromises()
  expect(document.activeElement).toBe(test.element)
  expect(card().get('.account-name').text()).toBe('Testing')
  expect(card().text()).toContain('Passed')
  expect(statusButton('Needs attention').text()).toMatch(/1$/)
  await switcher().trigger('click')
  await options().find(option => option.text().includes('Other'))!.trigger('click')
  expect(card().get('.account-name').text()).toBe('Other')
  expect(card().text()).not.toContain('Checked.')
  expect(card().find('[role="combobox"]').exists()).toBe(false)
})

it('keeps all project links available and filters both attached and unattached Accounts in the same card', async () => {
  const accounts = [{ ...account(1), project_ids: [1, 2, 3, 4] }, { ...account(2), project_ids: [] }]
  await open(false, url => url === globalUrl ? json({ providers, accounts }) : undefined)
  await search().setValue('Private workspace')
  expect(card().get('.account-name').text()).toBe('Research 1')
  expect(card().findAll('a').map(node => node.attributes('href'))).toEqual([1, 2, 3, 4].map(id => '/projects/' + id + '/connections'))
  await search().setValue('')
  await statusButton('Unattached').trigger('click')
  expect(card().get('.account-name').text()).toBe('Research 2')
  expect(card().findAll('a')).toHaveLength(0)
  expect(card().text()).toContain('Unattached')
  await search().setValue('Private workspace')
  await button('Clear filters').trigger('click')
  expect(document.activeElement).toBe(search().element)
})
