import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import HomeAgentHostStatus from './HomeAgentHostStatus.vue'
import { useHomeSubscriptions } from './useHomeSubscriptions'
import { useToastsStore } from '@/stores/toasts'
import type { DesktopAgentExecutionCapabilities } from '@/lib/desktop'

const originalFetch = globalThis.fetch
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const a = { account_ref: 'a', email: 'first@example.com', identity_status: 'verified' }
const b = { account_ref: 'b', email: 'second-long-account-email@example.com', identity_status: 'verified' }
function inventory(accounts = [a, b], desired: string | null = 'a', host = 'codex') {
  return { hosts: { [host]: { accounts, desired: { account_ref: desired, revision: 0 }, pending_enrollment: null } } }
}
function panel() {
  const store = useHomeSubscriptions()
  store.subscriptions.loading = false
  return mount(HomeAgentHostStatus, { props: {
    state: { kind: 'loaded', items: ['codex', 'claude-code', 'grok', 'antigravity'].map(host_key => ({ host_key, status_label: 'Connected', ok: true, available: true, connection_state: 'connected' as const })) },
    summary: 'Tools ready', subscriptions: store.subscriptions,
  }, attachTo: document.body })
}
const hostKeys = ['codex', 'claude-code', 'grok', 'claude-desktop', 'antigravity', 'hermes']
function detection(available: string[]) {
  return { kind: 'loaded' as const, items: hostKeys.map(host_key => ({ host_key,
    available: available.includes(host_key), connection_state: available.includes(host_key) ? 'connected' as const : 'unavailable' as const,
    status_label: available.includes(host_key) ? 'Connected' : 'Not detected',
  })) }
}
function emptyInventory() {
  return { hosts: Object.fromEntries(['codex', 'claude-code', 'grok'].map(host => [host,
    { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: null }])) }
}
const requests = (operation: string) => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes(operation))

async function openRemoval(name = 'Codex', label = a.email, inspector = false) {
  const body = new DOMWrapper(document.body)
  if (inspector) await body.get(`[aria-label="Manage ${name}"]`).trigger('click')
  const scope = inspector ? '[role="dialog"]' : `li[aria-label="${name}"]`
  await body.get(scope + ' button[aria-haspopup="menu"]').trigger('click')
  const actionName = `Remove ${label} from ${name}`
  const action = body.get(`[role="menuitem"][aria-label="${actionName}"]`)
  expect(action.attributes('title')).toBe(actionName)
  expect(action.find('svg').exists()).toBe(true)
  await action.trigger('click')
  const dialog = body.findAll('[role="dialog"]').at(-1)!
  expect(dialog.text()).toContain(actionName + ' in StackOS?')
  expect(dialog.get('button[data-variant="danger"]').text()).toBe('Remove account')
  return dialog
}
async function submitCodexRemoval() {
  const dialog = await openRemoval()
  await dialog.get('button[data-variant="danger"]').trigger('click')
}

describe('native account picker', () => {
  beforeEach(() => { setActivePinia(createPinia()) })
  afterEach(() => { useToastsStore().clear(); globalThis.fetch = originalFetch; document.body.innerHTML = ''; vi.useRealTimers() })

  it('keeps retained connections and missing quota rows in place during another probe', async () => {
    globalThis.fetch = vi.fn(async () => json(inventory())) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      const subscriptions = { checked_at: new Date().toISOString(), failed: false, loading: false, readings: {
        codex: { plan: 'Current plan', meters: [{ scope: 'Weekly', remaining_percent: 40, resets_at: null }] },
      } }
      await wrapper.setProps({ subscriptions })
      const cards = () => wrapper.findAll('.host-card').map(card => [card.attributes('aria-label'), card.classes().includes('compact')])
      const settled = cards()
      const count = wrapper.get('.connected-count').element
      const meter = wrapper.get('[role="meter"]').element
      const items = wrapper.props('state').items
      await wrapper.setProps({ state: { kind: 'loading', items }, subscriptions: { ...subscriptions, loading: true } })
      expect(wrapper.get('.connected-count').element).toBe(count)
      expect(wrapper.get('[role="meter"]').element).toBe(meter)
      expect(cards()).toEqual(settled)
      expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
      expect(wrapper.get('[aria-label="Refresh AI tools"]').attributes('aria-busy')).toBe('true')
      await wrapper.setProps({ state: { kind: 'loaded', items }, subscriptions: { ...subscriptions, failed: true } })
      await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toContain('Showing previous readings')
      expect(cards()).toEqual(settled)
    } finally { wrapper.unmount() }
  })

  it('displays the original readings and clock before detection without inventing connections or accounts', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-16T19:00:00Z'))
    globalThis.fetch = vi.fn(async () => json(inventory())) as typeof fetch
    const checked_at = '2026-12-15T23:45:00Z'
    const subscriptions = {
      checked_at, loading: true, failed: false,
      readings: { codex: { plan: 'Test plan', meters: [{ scope: 'Weekly', remaining_percent: 45, resets_at: '2026-12-16T16:00:00Z' }] } },
    }
    const wrapper = mount(HomeAgentHostStatus, { props: {
      state: { kind: 'loading', items: [] }, summary: 'Checking connections…', subscriptions,
    }, attachTo: document.body })
    try {
      const tool = wrapper.get('li[aria-label="Codex"]')
      expect(tool.get('[role="meter"]').attributes('aria-valuenow')).toBe('45')
      expect(tool.text()).toContain('Weekly')
      expect(tool.text()).toMatch(/Reset was Dec 16,? 8:00 AM/)
      expect(tool.text()).not.toContain('Connected')
      expect(wrapper.find('.connected-count').exists()).toBe(false)
      expect(wrapper.find('[aria-haspopup="menu"]').exists()).toBe(false)
      const caption = wrapper.get('.checked[role="status"]')
      expect(caption.get('time[datetime="' + checked_at + '"]').text()).toMatch(/Dec 15, 2026.*3:45 PM PST/)
      expect(caption.text()).toContain('Refreshing')
      expect(caption.text()).toContain('Resets in Pacific time')
      expect(fetch).not.toHaveBeenCalled()
      await tool.get('[aria-label="Manage Codex"]').trigger('click')
      const body = new DOMWrapper(document.body)
      const detail = () => body.get('[role="dialog"]')
      expect(detail().text()).toContain('45% left')
      expect(detail().text()).toMatch(/Dec 15.*3:45 PM PST/)
      expect(detail().text()).toContain('Refreshing')
      await wrapper.setProps({ state: { kind: 'loaded', items: [{ host_key: 'codex', available: true, connection_state: 'connected' }] } })
      await flushPromises()
      expect(tool.find('button[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      expect(detail().text()).toContain('Connected')
      const partial = { ...subscriptions, checked_at: '2026-12-16T19:00:00Z', loading: false, previousAt: { codex: checked_at } }
      await wrapper.setProps({ subscriptions: partial })
      expect(caption.text()).not.toContain('Refreshing')
      expect(caption.get('time').text()).toBe('11:00 AM PST')
      expect(caption.get('time').attributes('datetime')).toBe(partial.checked_at)
      expect(tool.text()).not.toContain('Last read')
      const clock = tool.get('.meter-value .cached-reading')
      expect(clock.attributes('role')).toBe('img')
      expect(clock.attributes('aria-label')).toMatch(/Cached quota from Dec 15.*3:45 PM PST/)
      expect(clock.attributes('title')).toBe(clock.attributes('aria-label'))
      expect(clock.find('svg').exists()).toBe(true)
      expect(tool.get('.reset').text()).toContain('Reset passed')
      expect(detail().text()).toMatch(/Last read Dec 15.*3:45 PM PST/)
      expect(detail().get('.previous time').attributes('datetime')).toBe(checked_at)
      expect(detail().find('.cached-reading').exists()).toBe(false)
      expect(detail().text()).toContain('Reset was')
      for (const surface of [tool, detail()]) expect(surface.text()).toContain('45% left')
      await wrapper.setProps({ subscriptions: { ...partial, previousAt: {} } })
      expect(tool.find('.cached-reading').exists()).toBe(false)
      expect(detail().text()).not.toContain('Last read')
      await wrapper.setProps({ state: { kind: 'error', denied: true, items: [], message: 'Denied' } })
      expect(wrapper.find('[role="meter"]').exists()).toBe(false)
      expect(body.find('[role="dialog"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('distinguishes absent tools from connected tools without quotas and tools needing repair', async () => {
    globalThis.fetch = vi.fn(async () => json({ hosts: {} })) as typeof fetch
    const wrapper = panel()
    try {
      const { items } = detection(['codex', 'hermes'])
      await wrapper.setProps({ state: { kind: 'loaded', items: items.map(host => host.host_key === 'grok'
        ? { host_key: 'grok', connection_state: 'repair_needed' as const, available: true } : host) } })
      const missing = wrapper.get('.absent-tools')
      expect(missing.findAll('li')).toHaveLength(3)
      expect(missing.text()).not.toContain('Quota unavailable')
      expect(wrapper.get('li[aria-label="Codex"]').text()).toContain('Quota unavailable')
      expect(wrapper.get('li[aria-label="hermes"]').text()).toContain('Connected')
      expect(wrapper.get('li[aria-label="Grok Build"]').text()).toContain('Repair needed')
      await missing.get('[aria-label="Manage Claude Code"]').trigger('click')
      expect(new DOMWrapper(document.body).get('[role="dialog"]').text()).toContain('Not detected')
    } finally { wrapper.unmount() }
  })

  it('shares a pending adoption between routes and retires only the refused host', async () => {
    let settle!: (value: Response) => void
    globalThis.fetch = vi.fn(url => String(url).includes('adoptAccount')
      ? new Promise<Response>(resolve => { settle = resolve }) : Promise.resolve(json(inventory([], null)))) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings = { codex: { plan: 'Ineligible plan', meters: [] }, grok: { plan: 'Independent plan', meters: [] } }
    const first = panel()
    await flushPromises()
    first.unmount()
    const second = panel()
    try {
      await flushPromises()
      settle(json({ detail: 'Adoption denied' }, 403))
      await flushPromises()
      expect(requests('adoptAccount')).toHaveLength(1)
      expect(second.text()).toContain('Adoption denied')
      expect(second.find('button[aria-label^="Codex account:"]').exists()).toBe(false)
      expect(second.text()).not.toContain('Ineligible plan')
      expect(second.text()).toContain('Independent plan')
    } finally { second.unmount() }
  })
  it('distinguishes equal native emails in both account menus without rendering opaque references', async () => {
    const users = [a, { ...b, email: a.email }]
    globalThis.fetch = vi.fn(async () => json(inventory(users))) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      const root = new DOMWrapper(document.body)
      for (const scope of ['li[aria-label="Codex"]', '[role="dialog"]']) {
        if (scope.startsWith('[')) await wrapper.get('[aria-label="Manage Codex"]').trigger('click')
        const trigger = root.get(scope + ' button[aria-haspopup="menu"]')
        expect(trigger.text()).toContain('#1')
        await trigger.trigger('click')
        const menu = root.get('[role="menu"]')
        const labels = menu.findAll('[role="menuitem"]:not([aria-label])').map(item => item.text())
        expect(menu.findAll('[aria-label^="Remove "]').map(item => item.attributes('aria-label'))).toEqual([
          'Remove ' + a.email + ' · #1 from Codex', 'Remove ' + a.email + ' · #2 from Codex',
        ])
        expect(menu.text()).not.toContain('Log out')
        expect(labels[0]).toContain(a.email + ' · #1')
        expect(labels[1]).toContain(a.email + ' · #2')
        await trigger.trigger('click')
      }
    } finally { wrapper.unmount() }
  })
  it('confirms an inactive identical-email account in the inspector without switching or clearing the current quota', async () => {
    const other = { ...b, account_ref: 'private-ref', email: a.email }
    globalThis.fetch = vi.fn(async url => String(url).includes('removeAccount')
      ? json({ data: inventory([a]).hosts.codex }) : json(inventory([a, other]))) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings.codex = { plan: 'Current plan', meters: [] }
    const wrapper = panel()
    try {
      await flushPromises()
      const dialog = await openRemoval('Codex', a.email + ' · #2', true)
      expect(dialog.text()).toContain(a.email + ' · #2')
      expect(dialog.html()).not.toContain(other.account_ref)
      const confirm = dialog.get<HTMLButtonElement>('button[data-variant="danger"]')
      expect(dialog.find('input[type="checkbox"]').exists()).toBe(false)
      expect(dialog.text()).toContain('stays signed in')
      expect(requests('removeAccount')).toHaveLength(0)
      await confirm.trigger('click')
      await flushPromises()
      expect(requests('removeAccount')).toHaveLength(1)
      expect(JSON.parse(String(requests('removeAccount')[0]![1]?.body)).arguments).toEqual({
        response_mode: 'raw', host_key: 'codex', account_ref: other.account_ref, expected_revision: 0, expected_current: false, sign_out_native: false,
      })
      expect(requests('selectAccount')).toHaveLength(0)
      expect(requests('subscriptions')).toHaveLength(0)
      expect(store.subscriptions.readings.codex?.plan).toBe('Current plan')
      expect(new DOMWrapper(document.body).findAll('[role="dialog"]')).toHaveLength(1)
      expect(wrapper.get('button[aria-haspopup="menu"]').attributes('title')).toBe(a.email)
    } finally { wrapper.unmount() }
  })

  it.each([['codex', 'Codex'], ['claude-code', 'Claude Code'], ['grok', 'Grok Build']])(
    'removes the last %s account without signing out by default and ignores stale inventory and quotas', async (host, name) => {
      let finishInventory!: (response: Response) => void
      let finishQuota!: (response: Response) => void
      let finishRemoval!: (response: Response) => void
      let reads = 0
      let probes = 0
      const old = inventory([a], 'a', host)
      const cleared = { accounts: [], desired: { account_ref: null, revision: 1 }, pending_enrollment: null }
      globalThis.fetch = vi.fn(async url => {
        if (String(url).includes('removeAccount')) return new Promise<Response>(resolve => { finishRemoval = resolve })
        if (String(url).includes('subscriptions')) return probes++ === 0
          ? new Promise<Response>(resolve => { finishQuota = resolve })
          : json({ checked_at: new Date().toISOString(), readings: { [host]: null }, selections: { [host]: cleared.desired } })
        return reads++ === 0 ? json(old) : new Promise<Response>(resolve => { finishInventory = resolve })
      }) as typeof fetch
      const store = useHomeSubscriptions()
      store.subscriptions.readings[host] = { plan: 'Old plan', meters: [] }
      const wrapper = panel()
      try {
        await flushPromises()
        const held = store.load(true)
        const dialog = await openRemoval(name)
        expect(dialog.text()).toContain(a.email)
        expect(dialog.text()).toContain('Also sign out of ' + name + ' on this Mac')
        expect(dialog.get<HTMLInputElement>('input[type="checkbox"]').element.checked).toBe(false)
        expect(dialog.text()).toContain('stays signed in')
        expect(dialog.text()).toContain('add it again later')
        expect(requests('removeAccount')).toHaveLength(0)
        await wrapper.setProps({ state: detection([host]) })
        const confirm = dialog.get<HTMLButtonElement>('button[data-variant="danger"]')
        await confirm.trigger('click')
        expect(confirm.element.disabled).toBe(true)
        expect(JSON.parse(String(requests('removeAccount')[0]![1]?.body)).arguments).toMatchObject({
          host_key: host, account_ref: a.account_ref, expected_revision: 0, expected_current: true, sign_out_native: false,
        })
        finishRemoval(json({ data: cleared }))
        await flushPromises()
        finishInventory(json(old))
        finishQuota(json({ checked_at: new Date().toISOString(), readings: { [host]: { plan: 'Stale plan', meters: [] } },
          selections: { [host]: old.hosts[host]!.desired } }))
        await held
        await flushPromises()
        expect(store.subscriptions.readings[host]).toBeNull()
        expect(requests('subscriptions')).toHaveLength(2)
        expect(requests('adoptAccount')).toHaveLength(0)
        await wrapper.get(`[aria-label="${name} account: Choose account"]`).trigger('click')
        expect(new DOMWrapper(document.body).get('[role="menu"]').text()).toBe('Add account')
      } finally { wrapper.unmount() }
    })

  it.each([[true, true], [true, false], [false, false]])('removes a native default (verified: %s, also sign out: %s) and allows re-adding', async (verified, signOut) => {
    const signedOut = { detail: 'Sign in', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }
    let removed = false
    const cleared = { accounts: [], desired: { account_ref: null, revision: 1 }, pending_enrollment: null }
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) {
        if (removed && !signOut) return json({ detail: 'Previously removed', data: { code: 'native_account_removed' } }, 422)
        return verified && !removed ? json({ data: a }) : json(signedOut, 400)
      }
      if (String(url).includes('removeAccount')) {
        removed = true
        return json({ data: cleared })
      }
      if (String(url).includes('subscriptions')) return json({
        checked_at: new Date().toISOString(), selections: { codex: cleared.desired }, readings: { codex: null },
      })
      if (String(url).includes('addAccount')) return json({ data: { status: 'pending', enrollment_ref: 'new',
        expires_at: new Date(Date.now() + 900_000).toISOString() } })
      return json({ hosts: { codex: removed ? cleared : {
        ...inventory([a], null).hosts.codex!, native_default_ref: verified ? undefined : a.account_ref,
      } } })
    }) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      const dialog = await openRemoval()
      const checkbox = dialog.get<HTMLInputElement>('input[type="checkbox"]')
      expect(checkbox.element.checked).toBe(false)
      if (signOut) {
        await checkbox.setValue(true)
        expect(dialog.text()).not.toContain('stays signed in')
      }
      await dialog.get('button[data-variant="danger"]').trigger('click')
      await flushPromises()
      expect(JSON.parse(String(requests('removeAccount')[0]![1]?.body)).arguments).toMatchObject({
        expected_current: true, sign_out_native: signOut,
      })
      await wrapper.setProps({ state: { ...wrapper.props('state') } })
      await flushPromises()
      expect(requests('adoptAccount')).toHaveLength(2)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      await wrapper.get('[aria-label="Codex account: Choose account"]').trigger('click')
      const add = new DOMWrapper(document.body).get('[role="menuitem"]')
      expect(add.text()).toBe('Add account')
      await add.trigger('click')
      await flushPromises()
      expect(requests('addAccount')).toHaveLength(1)
      expect(document.body.textContent).toContain('Complete sign-in')
    } finally { wrapper.unmount() }
  })

  it('does not submit a cancelled removal or a stale confirmation after a refresh', async () => {
    let changed = false
    globalThis.fetch = vi.fn(async url => String(url).includes('subscriptions')
      ? json({ checked_at: new Date().toISOString(), selections: { codex: { account_ref: 'b', revision: 0 } }, readings: { codex: null } })
      : json(inventory([a, b], changed ? 'b' : 'a'))) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      const cancelled = await openRemoval()
      await cancelled.get('input[type="checkbox"]').setValue(true)
      await cancelled.findAll('button').find(item => item.text() === 'Cancel')!.trigger('click')
      expect(requests('removeAccount')).toHaveLength(0)
      const dialog = await openRemoval('Codex', b.email)
      expect(dialog.find('input[type="checkbox"]').exists()).toBe(false)
      changed = true
      await wrapper.setProps({ state: { ...wrapper.props('state') } })
      await flushPromises()
      expect(dialog.text()).toContain('stays signed in')
      await dialog.get('button[data-variant="danger"]').trigger('click')
      await flushPromises()
      expect(requests('removeAccount')).toHaveLength(0)
      expect(wrapper.get('[role="alert"]').text()).toContain('Accounts changed')
      expect(wrapper.get('button[aria-haspopup="menu"]').attributes('title')).toBe(b.email)
    } finally { wrapper.unmount() }
  })

  it('keeps the account and its quota when a managed worker blocks explicit native sign-out', async () => {
    globalThis.fetch = vi.fn(async url => String(url).includes('removeAccount')
      ? json({ detail: 'Let it finish before signing out.', data: { code: 'account_logout_busy' } }, 409) : json(inventory())) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings.codex = { plan: 'Current plan', meters: [] }
    const wrapper = panel()
    try {
      await flushPromises()
      const dialog = await openRemoval()
      await dialog.get('input[type="checkbox"]').setValue(true)
      await dialog.get('button[data-variant="danger"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toContain('Let it finish before signing out.')
      expect(wrapper.get('button[aria-haspopup="menu"]').attributes('title')).toBe(a.email)
      expect(store.subscriptions.readings.codex?.plan).toBe('Current plan')
      expect(requests('listAccounts')).toHaveLength(1)
      expect(requests('subscriptions')).toHaveLength(0)
      expect(useToastsStore().items).toHaveLength(0)
      const retry = await openRemoval()
      expect(retry.get<HTMLInputElement>('input[type="checkbox"]').element.checked).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each(['selectAccount', 'removeAccount'])('retires the stale selection on %s conflict and requires fresh inventory', async operation => {
    let finish!: (value: Response) => void
    let stale = false
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes(operation)) {
        stale = true
        return json({ detail: 'Selection changed', data: { code: 'stale_selection' } }, 409)
      }
      if (String(url).includes('subscriptions')) return json({
        checked_at: new Date().toISOString(), selections: { codex: { account_ref: 'b', revision: 2 } },
        readings: { codex: { plan: 'Current plan', meters: [] } },
      })
      return stale ? new Promise<Response>(resolve => { finish = resolve }) : json(inventory())
    }) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings.codex = { plan: 'Superseded plan', meters: [] }
    const wrapper = panel()
    try {
      await flushPromises()
      if (operation === 'removeAccount') await submitCodexRemoval()
      else {
        await wrapper.get('[aria-label="Codex account: first@example.com"]').trigger('click')
        await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text() === b.email)!.trigger('click')
      }
      await flushPromises()
      expect(requests('listAccounts')).toHaveLength(2)
      expect(wrapper.text()).not.toContain('Superseded plan')
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(false)
      const updated = inventory([a, b], 'b')
      updated.hosts.codex!.desired.revision = 2
      finish(json(updated))
      await flushPromises()
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(wrapper.get('[aria-label^="Codex account:"]').attributes('title')).toBe(b.email)
      expect(wrapper.text()).toContain('Current plan')
    } finally { wrapper.unmount() }
  })
  it('shows runnable version, unavailable CLI and MCP-only independently of connection', async () => {
    globalThis.fetch = vi.fn(async () => json(inventory())) as typeof fetch
    const wrapper = panel()
    const execution: DesktopAgentExecutionCapabilities = {
      sandboxes: ['workspace-write'], review_sandbox: 'normal', models: [],
      custom_models: false, provider_selection: false, profile_selection: false,
      requires_provider_model: false, notes: '', sources: [], checked_on: '2026-11-22',
      credential_status: 'not_checked', model_access: 'not_checked',
    }
    try {
      await wrapper.setProps({ state: { kind: 'loaded', items: [
        { host_key: 'codex', connection_state: 'connected', available: true, agent_execution: { ...execution, runnable: 'available', cli_version: '0.171.0' } },
        { host_key: 'hermes', display_name: 'Hermes', connection_state: 'connected', available: true, agent_execution: { ...execution, runnable: 'unavailable', cli_version: null } },
        { host_key: 'claude-desktop', display_name: 'Claude Desktop', connection_state: 'connected', available: true, agent_execution: { ...execution, sandboxes: [], runnable: 'unsupported' } },
      ] } })
      await flushPromises()
      expect(wrapper.get('li[aria-label="Codex"]').text()).toContain('CLI ready · v0.171.0')
      expect(wrapper.get('li[aria-label="Hermes"]').text()).toContain('CLI unavailable')
      expect(wrapper.get('li[aria-label="Claude Desktop"]').text()).toContain('MCP only')
      expect(wrapper.findAll('li.host-card').every(card => card.text().includes('Connected'))).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('renders Antigravity native windows through the operation caller and retains unavailable state independently', async () => {
    let reading: unknown = { plan: 'Antigravity Starter Quota', meters: [
      { scope: 'Gemini Models · Weekly', remaining_percent: 0, resets_at: '2099-01-01T00:00:00Z' },
      { scope: 'Claude and GPT models · Weekly', remaining_percent: 25, resets_at: '2099-01-02T00:00:00Z' },
    ] }
    globalThis.fetch = vi.fn(async url => String(url).includes('subscriptions')
      ? json({ checked_at: new Date().toISOString(), selections: { codex: { account_ref: null, revision: 0 } }, readings: { antigravity: reading, codex: { plan: 'ChatGPT Pro', meters: [] } } })
      : String(url).includes('adoptAccount') ? json({ data: a }) : json(emptyInventory())) as typeof fetch
    const store = useHomeSubscriptions()
    await store.load(true)
    const wrapper = panel()
    try {
      await flushPromises()
      const card = () => wrapper.get('li[aria-label="Antigravity"]')
      expect(card().get('img').attributes('src')).toBe('/images/antigravity.png')
      expect(card().text()).toContain('Connected')
      expect(card().text()).toContain('Antigravity Starter Quota')
      expect(card().text()).not.toContain('Plan unavailable')
      expect(card().findAll('[role="meter"]').map(meter => meter.attributes('aria-valuenow'))).toEqual(['0', '25'])
      expect(card().findAll('.app-meter').map(meter => meter.classes().includes('low'))).toEqual([true, false])
      expect(card().findAll('.meter-value > span').map(meter => meter.text())).toEqual(['100% used', '75% used'])
      expect(card().findAll('time').map(time => time.attributes('datetime'))).toEqual(['2099-01-01T00:00:00Z', '2099-01-02T00:00:00Z'])
      expect(card().find('[aria-haspopup="menu"]').exists()).toBe(false)
      reading = { ...(reading as object), plan: null }
      await store.load(true)
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(card().text()).toContain('Plan unavailable')
      expect(card().text()).not.toContain('Antigravity Starter Quota')
      expect(card().findAll('[role="meter"]').map(meter => meter.attributes('aria-valuenow'))).toEqual(['0', '25'])
      reading = null
      await store.load(true)
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(card().text()).toContain('Connected')
      expect(card().text()).toContain('Quota unavailable')
      expect(card().find('[role="meter"]').exists()).toBe(false)
      expect(wrapper.get('li[aria-label="Codex"]').text()).toContain('ChatGPT Pro')
      reading = { plan: null, meters: [{ scope: 'Gemini Models · Weekly', remaining_percent: 100, resets_at: null }] }
      await store.load(true)
      await wrapper.setProps({ subscriptions: store.subscriptions, state: detection([]) })
      expect(card().text()).toContain('Not detected')
      expect(card().get('[role="meter"]').attributes('aria-valuenow')).toBe('100')
      expect(card().find('.app-meter.low').exists()).toBe(false)
      expect(card().text()).toContain('0% used')
    } finally { wrapper.unmount() }
  })

  it('rounds each reset to its nearest Pacific minute and preserves source times in the card and inspector', async () => {
    const resets = [
      '2026-12-16T15:59:59.577Z', '2026-12-16T16:00:00.577Z', '2026-12-16T16:01:00.577Z',
      '2026-03-08T09:59:59.577Z', 'invalid', null,
    ]
    const meters = resets.map((resets_at, index) => ({ scope: 'Model ' + index, remaining_percent: 60, resets_at }))
    globalThis.fetch = vi.fn(async url => String(url).includes('subscriptions')
      ? json({ checked_at: new Date().toISOString(), readings: { 'claude-code': { plan: null, meters } } })
      : json(inventory())) as typeof fetch
    const store = useHomeSubscriptions()
    const wrapper = panel()
    try {
      await flushPromises()
      await store.load(true)
      await wrapper.setProps({ subscriptions: store.subscriptions })
      const card = wrapper.get('li[aria-label="Claude Code"]')
      await card.get('[aria-label="Manage Claude Code"]').trigger('click')
      const inspector = new DOMWrapper(document.body).get('[role="dialog"]')
      for (const surface of [card, inspector]) {
        expect(surface.findAll('.app-meter')).toHaveLength(meters.length)
        const times = surface.findAll('.reset time')
        expect(times.map(time => time.attributes('datetime'))).toEqual(resets.slice(0, 4))
        expect(times.map(time => time.text().replace(/\s/g, ' '))).toEqual([
          'Dec 16, 8:00 AM', 'Dec 16, 8:00 AM', 'Dec 16, 8:01 AM', 'Mar 8, 3:00 AM',
        ])
        expect(surface.findAll('.reset').slice(4).map(el => el.text())).toEqual(['Reset unavailable', 'Reset unavailable'])
      }
    } finally { wrapper.unmount() }
  })

  it('keeps each model and window concise after loading while announcing and inspecting the full scope', async () => {
    const meters = [
      { scope: 'Gemini Models · Weekly · Weekly Limit Remaining (gemini-weekly)', remaining_percent: 0.12, resets_at: '2099-01-01T00:00:00Z' },
      { scope: 'Claude and GPT models · Weekly · Weekly Limit Remaining (3p-weekly)', remaining_percent: 100, resets_at: null },
    ]
    globalThis.fetch = vi.fn(async url => String(url).includes('subscriptions')
      ? json({ checked_at: new Date().toISOString(), readings: { antigravity: { plan: null, meters } } })
      : json(inventory())) as typeof fetch
    const store = useHomeSubscriptions()
    const wrapper = panel()
    try {
      await flushPromises()
      const loading = store.load(true)
      await wrapper.vm.$nextTick()
      const card = wrapper.get('li[aria-label="Antigravity"]')
      expect(card.findAll('.app-meter')).toHaveLength(2)
      expect(card.text()).toContain('Checking quota')
      await loading
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(card.findAll('.meter-heading > span:first-child').map(el => el.text()))
        .toEqual(['Gemini · Weekly', 'Claude & GPT · Weekly'])
      expect(card.findAll('.meter-value strong').map(el => el.text())).toEqual(['0.12% left', '100% left'])
      expect(card.findAll('.meter-value > span').map(el => el.text())).toEqual(['99.88% used', '0% used'])
      expect(card.get('time').attributes('datetime')).toBe(meters[0]!.resets_at)
      expect(card.findAll('.reset')[1]!.text()).toBe('Reset unavailable')
      await card.get('[aria-label="Manage Antigravity"]').trigger('click')
      const detail = new DOMWrapper(document.body).get('[role="dialog"]')
      expect(detail.findAll('.meter-heading > span:first-child').map(el => el.text())).toEqual(meters.map(m => m.scope))
      for (const surface of [card, detail]) {
        expect(surface.findAll('[role="meter"]').map(el => el.attributes('aria-label')))
          .toEqual(meters.map(m => 'Antigravity ' + m.scope + ' allowance remaining'))
        expect(surface.findAll('[role="meter"] canvas[aria-hidden="true"]')).toHaveLength(2)
        expect(surface.findAll('[role="meter"]').map(el => el.attributes('aria-valuetext')))
          .toEqual(['0.12% left, 99.88% used', '100% left, 0% used'])
      }
    } finally { wrapper.unmount() }
  })

  it('preserves distinct bucket identities and unfamiliar scope text when a short name would be ambiguous', async () => {
    const scopes = [
      'Preview · Weekly · Weekly Limit Remaining (tier-one)',
      'Preview · Weekly · Weekly Limit Remaining (tier-two)',
      'Trial · Weekly',
      'Trial · Weekly · Weekly Limit Remaining (extra)',
      'Preview · Weekly · Reserved models (team)',
      'Long-model-name-that-enters-one-long-unusual-word-on-compact-panels',
    ]
    globalThis.fetch = vi.fn(async () => json(inventory())) as typeof fetch
    useHomeSubscriptions().subscriptions.readings.antigravity = {
      plan: null, meters: scopes.map(scope => ({ scope, remaining_percent: 0, resets_at: null })),
    }
    const wrapper = panel()
    try {
      await flushPromises()
      const card = wrapper.get('li[aria-label="Antigravity"]')
      expect(card.findAll('.meter-heading > span:first-child').map(el => el.text())).toEqual(scopes)
    } finally { wrapper.unmount() }
  })

  it.each([null, 'codex', 'claude-code', 'grok'])('keeps six optional cards and adopts only %s', async host => {
    globalThis.fetch = vi.fn(async url => String(url).includes('adoptAccount')
      ? json({ detail: 'Sign in', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }, 400)
      : json(emptyInventory())) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(host ? [host] : []) })
      await flushPromises()
      expect(wrapper.findAll('.host-card')).toHaveLength(6)
      expect(requests('adoptAccount').map(([, init]) => JSON.parse(String(init?.body)).arguments.host_key)).toEqual(host ? [host] : [])
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      if (host) {
        const name = host === 'grok' ? 'Grok Build' : host === 'codex' ? 'Codex' : 'Claude Code'
        await wrapper.get(`[aria-label="${name} account: Choose account"]`).trigger('click')
        expect(new DOMWrapper(document.body).get('[role="menu"]').text()).toContain('Add account')
      }
    } finally { wrapper.unmount() }
  })

  it.each(['refresh', 'availability'])('retries failed adoption only through %s and clears obsolete errors', async retry => {
    let fail = true
    globalThis.fetch = vi.fn(async url => String(url).includes('adoptAccount')
      ? fail ? json({ detail: 'Grok adoption failed' }, 503) : json({ data: a })
      : json(emptyInventory())) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['grok']) }); await flushPromises()
      expect(wrapper.text()).toContain('Grok adoption failed')
      const count = requests('adoptAccount').length
      await wrapper.setProps({ summary: 'Unrelated render' }); await flushPromises()
      expect(requests('adoptAccount')).toHaveLength(count)
      fail = false
      if (retry === 'refresh') await wrapper.findAll('button').find(b => b.text() === 'Refresh')!.trigger('click')
      else {
        await wrapper.setProps({ state: detection([]) }); await flushPromises()
        expect(wrapper.text()).not.toContain('Grok adoption failed')
        await wrapper.setProps({ state: detection(['grok']) })
      }
      await flushPromises()
      expect(requests('adoptAccount')).toHaveLength(count + 1)
      expect(wrapper.find('[aria-label="Grok Build account: first@example.com"]').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('Grok adoption failed')
    } finally { wrapper.unmount() }
  })

  it('shows a shared inventory failure once, retaining healthy card content', async () => {
    let fail = false
    globalThis.fetch = vi.fn(async () => fail ? json({ detail: 'Store unavailable' }, 503) : json(inventory())) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      fail = true
      await wrapper.findAll('button').find(b => b.text() === 'Refresh')!.trigger('click'); await flushPromises()
      expect(wrapper.text().match(/Accounts unavailable\. Try Refresh\./g)).toHaveLength(1)
      expect(wrapper.findAll('.host-card [role="alert"]')).toHaveLength(0)
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      fail = false
      await wrapper.findAll('button').find(b => b.text() === 'Refresh')!.trigger('click'); await flushPromises()
      expect(wrapper.text()).not.toContain('Accounts unavailable.')
    } finally { wrapper.unmount() }
  })

  it('forgets a removed native identity when the tool returns signed out', async () => {
    let signedOut = false
    globalThis.fetch = vi.fn(async url => String(url).includes('adoptAccount')
      ? signedOut ? json({ detail: 'Sign in', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }, 400) : json({ data: a })
      : json(inventory([a], null))) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      await wrapper.setProps({ state: detection([]) }); await flushPromises()
      signedOut = true
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      expect(wrapper.find('[aria-label="Codex account: Choose account"]').exists()).toBe(true)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([
    ['selectAccount', 401], ['selectAccount', 403],
    ['removeAccount', 401], ['removeAccount', 403],
    ['completeAccountEnrollment', 401], ['completeAccountEnrollment', 403],
  ] as const)('ignores a held inventory after %s returns HTTP %s until a fresh read', async (operation, status) => {
    vi.useFakeTimers()
    const enrolling = operation === 'completeAccountEnrollment'
    const pending = { enrollment_ref: 'held-codex', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    const initial = inventory()
    const old = { hosts: { codex: { ...initial.hosts.codex!, pending_enrollment: enrolling ? pending : null } } }
    let release!: (value: Response) => void
    let reads = 0
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes(operation)) return json({ detail: 'Permission lost' }, status)
      if (String(url).includes('subscriptions')) return json({
        checked_at: new Date().toISOString(),
        selections: { codex: { account_ref: 'b', revision: 0 } },
        readings: { codex: { plan: 'Fresh plan', meters: [] } },
      })
      if (++reads === 1) return json(old)
      if (reads === 2) return new Promise<Response>(resolve => { release = resolve })
      return json(inventory([b], 'b'))
    }) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings.codex = { plan: 'Old plan', meters: [] }
    const wrapper = panel()
    const picker = 'button[aria-label^="Codex account:"]'
    try {
      await flushPromises()
      expect(wrapper.get(picker).attributes('title')).toBe(a.email)
      expect(wrapper.text()).toContain('Old plan')
      await wrapper.setProps({ state: { ...wrapper.props('state') } })
      await flushPromises()
      expect(requests('listAccounts')).toHaveLength(2)
      if (enrolling) await vi.advanceTimersByTimeAsync(2000)
      else if (operation === 'removeAccount') await submitCodexRemoval()
      else {
        await wrapper.get(picker).trigger('click')
        await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text() === b.email)!.trigger('click')
      }
      await flushPromises()
      expect(wrapper.text()).toContain('Permission lost')
      expect(wrapper.find(picker).exists()).toBe(false)
      expect(wrapper.text()).not.toContain('Old plan')
      release(json(old))
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2150)
      await flushPromises()
      expect(requests(operation)).toHaveLength(1)
      expect(wrapper.find(picker).exists()).toBe(false)
      expect(document.querySelector('[role="dialog"] time')).toBeNull()
      expect(store.subscriptions.readings.codex).toBeNull()
      expect(requests('subscriptions')).toHaveLength(0)
      await wrapper.get('[aria-label="Refresh AI tools"]').trigger('click')
      await flushPromises()
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(requests('listAccounts')).toHaveLength(3)
      expect(wrapper.get(picker).attributes('title')).toBe(b.email)
      expect(wrapper.text()).toContain('Fresh plan')
      expect(wrapper.text()).not.toContain('Permission lost')
    } finally { wrapper.unmount() }
  })

  it('retires the matching enrollment and stops polling after denied access', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'denied-claude', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    globalThis.fetch = vi.fn(async url => String(url).includes('completeAccountEnrollment')
      ? json({ detail: 'No longer authorized' }, 403)
      : json({ hosts: { 'claude-code': { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: pending } } })) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      expect(document.querySelector('[role="dialog"] time')).not.toBeNull()
      await vi.advanceTimersByTimeAsync(6000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(1)
      expect(document.querySelector('[role="dialog"] time')).toBeNull()
    } finally { wrapper.unmount(); vi.useRealTimers() }
  })

  it('pauses removed-host polling, resumes on return and keeps keyboard Cancel and cleanup evidence', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'retained-claude', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    let value = pending
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('completeAccountEnrollment')) return json({ data: value })
      if (String(url).includes('cancelAccountEnrollment')) { value = { ...pending, status: 'cancelled', cleanup_pending: true } as typeof pending; return json({ data: value }) }
      return json({ hosts: { 'claude-code': { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: value } } })
    }) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection([]) }); await flushPromises()
      expect(document.body.textContent).toContain('Sign-in checks paused')
      expect(document.querySelector('[role="dialog"] time')?.getAttribute('datetime')).toBe(pending.expires_at)
      expect([...document.querySelectorAll('[role="dialog"] button')].some(b => b.textContent?.trim() === 'Refresh')).toBe(true)
      await vi.advanceTimersByTimeAsync(6000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(0)
      await wrapper.setProps({ state: detection(['claude-code']) }); await flushPromises()
      await vi.advanceTimersByTimeAsync(2000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(1)
      await wrapper.setProps({ state: detection([]) }); await flushPromises()
      await vi.advanceTimersByTimeAsync(6000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(1)
      const cancel = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === 'Cancel')!
      cancel.focus()
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }))
      expect(document.querySelector('[role="dialog"]')?.contains(document.activeElement)).toBe(true)
      cancel.click(); await flushPromises()
      expect(requests('cancelAccountEnrollment')).toHaveLength(1)
      expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
      expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('fences a held adoption after removal or unmount (unmount: %s)', async unmount => {
    let finish!: (response: Response) => void
    globalThis.fetch = vi.fn(async url => String(url).includes('adoptAccount')
      ? new Promise<Response>(resolve => { finish = resolve })
      : json({ hosts: { ...emptyInventory().hosts, ...inventory().hosts } })) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['codex', 'grok']) }); await flushPromises()
      if (unmount) wrapper.unmount()
      else await wrapper.setProps({ state: detection(['codex']) })
      finish(json({ detail: 'Obsolete error' }, 503)); await flushPromises()
      expect(wrapper.text()).not.toContain('Obsolete error')
      expect(requests('adoptAccount')).toHaveLength(1)
      if (!unmount) expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
    } finally { if (!unmount) wrapper.unmount() }
  })

  it('expires unavailable enrollment without polling and retries uncertain cleanup explicitly', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'expiring-claude', status: 'pending', expires_at: new Date(Date.now() + 3000).toISOString() }
    let cleaned = false
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('cancelAccountEnrollment')) { cleaned = true; return json({ data: { ...pending, status: 'expired', cleanup_pending: false } }) }
      return json({ hosts: { 'claude-code': { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: cleaned ? null : pending } } })
    }) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection([]) }); await flushPromises()
      await vi.advanceTimersByTimeAsync(4000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(0)
      expect(document.body.textContent).toContain('Sign-in expired')
      expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
      const retry = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === 'Retry cleanup')!
      expect(retry.disabled).toBe(false)
      retry.click(); await flushPromises()
      expect(requests('cancelAccountEnrollment')).toHaveLength(1)
      expect(document.querySelector('[role="dialog"]')).toBeNull()
    } finally { wrapper.unmount() }
  })

  it('restores canonical pending_cleanups after cancel and remount until cleanup is confirmed', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'retired-claude', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString(), cleanup_pending: false }
    let cancellations = 0
    globalThis.fetch = vi.fn(async (url, init) => {
      if (String(url).includes('cancelAccountEnrollment')) {
        expect(JSON.parse(String(init?.body)).arguments).toMatchObject({ host_key: 'claude-code', enrollment_ref: pending.enrollment_ref })
        cancellations++
        return json({ data: { ...pending, status: 'cancelled', cleanup_pending: cancellations < 3 } })
      }
      return json({ hosts: { ...inventory().hosts, 'claude-code': {
        accounts: [], desired: { account_ref: null, revision: 0 },
        pending_enrollment: cancellations === 0 ? pending : null,
        pending_cleanups: cancellations > 0 && cancellations < 3 ? [{ ...pending, status: 'cancelled', cleanup_pending: true }] : [],
      } } })
    }) as typeof fetch
    const clickDialog = async (label: string) => {
      const button = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(b => b.textContent?.trim() === label)!
      expect(button.disabled).toBe(false)
      button.click(); await flushPromises()
    }
    let wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      await clickDialog('Cancel')
      expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
      wrapper.unmount()
      wrapper = panel()
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      expect(document.body.textContent).toContain('Sign-in cancelled')
      expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      await vi.advanceTimersByTimeAsync(6000); await flushPromises()
      expect(requests('completeAccountEnrollment')).toHaveLength(0)
      await clickDialog('Retry cleanup')
      expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
      await clickDialog('Retry cleanup')
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      expect(requests('cancelAccountEnrollment')).toHaveLength(3)
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('restores every canonical cleanup before a separate pending enrollment', async () => {
    const pending = { enrollment_ref: 'new-codex', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    const cleanups = ['old-claude', 'failed-claude'].map((enrollment_ref, index) => ({ ...pending, enrollment_ref, status: index ? 'failed' : 'cancelled', cleanup_pending: true }))
    globalThis.fetch = vi.fn(async (url, init) => {
      if (String(url).includes('cancelAccountEnrollment')) {
        const args = JSON.parse(String(init?.body)).arguments
        expect(args).toMatchObject({ host_key: 'claude-code', enrollment_ref: cleanups[0]!.enrollment_ref })
        return json({ data: { ...cleanups.shift(), cleanup_pending: false } })
      }
      return json({ hosts: {
        codex: { ...inventory().hosts.codex, pending_enrollment: pending, pending_cleanups: [] },
        'claude-code': { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: null, pending_cleanups: [...cleanups] },
      } })
    }) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['codex']) }); await flushPromises()
      for (let index = 0; index < 2; index++) {
        expect(document.body.textContent).toContain('Native sign-in cleanup is still pending')
        const retry = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(b => b.textContent?.trim() === 'Retry cleanup')!
        retry.click(); await flushPromises()
      }
      expect(document.body.textContent).not.toContain('Native sign-in cleanup is still pending')
      expect(document.body.textContent).toContain('Complete sign-in in the native browser')
      expect(document.querySelector('[role="dialog"] time')?.getAttribute('datetime')).toBe(pending.expires_at)
      expect(requests('cancelAccountEnrollment')).toHaveLength(2)
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('retires a held completion on unmount without restarting polling', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'unmounted', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    let finish!: (response: Response) => void
    globalThis.fetch = vi.fn(async url => String(url).includes('completeAccountEnrollment')
      ? new Promise<Response>(resolve => { finish = resolve })
      : json({ hosts: { grok: { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: pending } } })) as typeof fetch
    const wrapper = panel()
    await wrapper.setProps({ state: detection(['grok']) }); await flushPromises()
    await vi.advanceTimersByTimeAsync(2000); await flushPromises()
    wrapper.unmount()
    finish(json({ data: pending })); await flushPromises()
    await vi.advanceTimersByTimeAsync(10000); await flushPromises()
    expect(requests('completeAccountEnrollment')).toHaveLength(1)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it('does not let a held completion revive cancelled enrollment or polling', async () => {
    vi.useFakeTimers()
    const pending = { enrollment_ref: 'held-grok', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    let finish!: (response: Response) => void
    let cancelled = false
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) return json({ detail: 'Sign in', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }, 400)
      if (String(url).includes('completeAccountEnrollment')) return new Promise<Response>(resolve => { finish = resolve })
      if (String(url).includes('cancelAccountEnrollment')) { cancelled = true; return json({ data: { ...pending, status: 'cancelled' } }) }
      return json({ hosts: { grok: { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: cancelled ? null : pending } } })
    }) as typeof fetch
    const wrapper = panel()
    try {
      await wrapper.setProps({ state: detection(['grok']) }); await flushPromises()
      await vi.advanceTimersByTimeAsync(2000); await flushPromises()
      await wrapper.setProps({ state: detection([]) }); await flushPromises()
      const cancel = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === 'Cancel')!
      expect(cancel.disabled).toBe(false)
      cancel.click(); await flushPromises()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      finish(json({ data: pending })); await flushPromises()
      await wrapper.setProps({ state: detection(['grok']) }); await flushPromises()
      await vi.advanceTimersByTimeAsync(6000); await flushPromises()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      expect(requests('completeAccountEnrollment')).toHaveLength(1)
    } finally { wrapper.unmount() }
  })

  it('waits for host detection and never adopts an uninstalled host', async () => {
    const empty = { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: null }
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) return json({ data: a })
      return json({ hosts: { codex: { ...empty }, grok: { ...empty } } })
    }) as typeof fetch
    const store = useHomeSubscriptions()
    const wrapper = mount(HomeAgentHostStatus, { props: {
      state: { kind: 'loading', items: [] }, summary: '', subscriptions: store.subscriptions,
    } })
    try {
      await flushPromises()
      expect(fetch).not.toHaveBeenCalled()
      await wrapper.setProps({ state: { kind: 'loaded', items: [
        { host_key: 'codex', status_label: 'Connected', available: true, connection_state: 'connected' },
        { host_key: 'grok', status_label: 'Not detected', available: false, connection_state: 'unavailable' },
      ] } })
      await flushPromises()
      const calls = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('adoptAccount'))
      expect(calls).toHaveLength(1)
      expect(JSON.parse(String(calls[0]![1]?.body)).arguments.host_key).toBe('codex')
      expect(wrapper.find('[aria-label="Grok Build accounts"]').exists()).toBe(false)
      await wrapper.setProps({ summary: 'Updated summary' })
      await flushPromises()
      expect(fetch).toHaveBeenCalledTimes(2)
      const items = wrapper.props('state').items
      await wrapper.setProps({ state: { kind: 'loading', items } })
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      await wrapper.setProps({ state: { kind: 'error', items, message: 'Status unavailable' } })
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      expect(fetch).toHaveBeenCalledTimes(2)
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('handles detection changes during an account read (retired: %s)', async retired => {
    let finishRead!: (response: Response) => void
    let reads = 0
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) return json({ data: a })
      if (++reads === 1) return new Promise<Response>(resolve => { finishRead = resolve })
      return json({ hosts: {
        ...inventory().hosts,
        grok: { accounts: [], desired: { account_ref: null, revision: 0 }, pending_enrollment: null },
      } })
    }) as typeof fetch
    const store = useHomeSubscriptions()
    const wrapper = mount(HomeAgentHostStatus, { props: {
      state: { kind: 'loaded', items: [
        { host_key: 'codex', available: true, connection_state: 'connected' },
        { host_key: 'grok', available: false, connection_state: 'unavailable' },
      ] }, summary: '', subscriptions: store.subscriptions,
    } })
    try {
      await flushPromises()
      await wrapper.setProps({ state: { kind: 'loaded', items: [
        { host_key: 'codex', available: true, connection_state: 'connected' },
        { host_key: 'grok', available: true, connection_state: 'connected' },
      ] } })
      expect(reads).toBe(1)
      if (retired) wrapper.unmount()
      finishRead(json(inventory()))
      await flushPromises()
      const adoptions = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('adoptAccount'))
      expect(reads).toBe(retired ? 1 : 2)
      expect(adoptions).toHaveLength(retired ? 0 : 1)
      if (!retired) {
        expect(JSON.parse(String(adoptions[0]![1]?.body)).arguments.host_key).toBe('grok')
        expect(wrapper.find('[aria-label="Grok Build account: first@example.com"]').exists()).toBe(true)
      }
    } finally { if (!retired) wrapper.unmount() }
  })

  it.each([['codex', 'Codex'], ['claude-code', 'Claude Code'], ['grok', 'Grok Build']])('shows %s switching and continuation guidance before a slow quota refresh finishes', async (host, name) => {
    let finishSwitch!: (response: Response) => void
    let finishQuota!: (response: Response) => void
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('selectAccount')) return new Promise<Response>(resolve => { finishSwitch = resolve })
      if (String(url).includes('subscriptions')) return new Promise<Response>(resolve => { finishQuota = resolve })
      return json(inventory([a, b], 'a', host))
    }) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings[host] = { plan: 'A plan', meters: [] }
    const wrapper = panel()
    try {
      await flushPromises()
      await wrapper.get(`[aria-label="${name} account: first@example.com"]`).trigger('click')
      await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text().includes(b.email))!.trigger('click')
      const pending = wrapper.get<HTMLButtonElement>(`[aria-label="${name} account: first@example.com"]`)
      expect(pending.element.disabled).toBe(true)
      expect(pending.attributes('aria-busy')).toBe('true')
      expect(pending.get('[role="status"]').text()).toBe('Switching account…')
      expect(pending.find('.animate-spin').exists()).toBe(true)
      expect(useToastsStore().items).toHaveLength(0)

      finishSwitch(json({ data: { account_ref: 'b', revision: 1 } }))
      await flushPromises()
      const selected = wrapper.get<HTMLButtonElement>(`[aria-label="${name} account: second-long-account-email@example.com"]`)
      expect(selected.element.disabled).toBe(false)
      expect(selected.attributes('aria-busy')).toBeUndefined()
      expect(store.subscriptions.loading).toBe(true)
      expect(store.subscriptions.readings[host]).toBeNull()
      expect(useToastsStore().items.at(-1)).toMatchObject({
        kind: 'success', title: 'Account switched',
        detail: 'StackOS managed workers can now continue their saved conversations unless stopped. Restart external terminals to use this account.',
      })

      finishQuota(json({ detail: 'Quota temporarily unavailable' }, 503))
      await flushPromises()
      await wrapper.setProps({ subscriptions: store.subscriptions })
      expect(wrapper.find(`[aria-label="${name} account: second-long-account-email@example.com"]`).exists()).toBe(true)
      expect(store.subscriptions.failed).toBe(true)
      expect(wrapper.text()).toContain('Couldn’t refresh subscription quotas.')
      expect(wrapper.get(`li[aria-label="${name}"]`).find('[role="alert"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('uses the real operation caller, keyboard menu and successful selection even at zero quota', async () => {
    let finishOldRead!: (response: Response) => void
    let quotaReads = 0
    globalThis.fetch = vi.fn(async (url, init) => {
      const args = JSON.parse(String(init?.body)).arguments
      if (String(url).includes('selectAccount')) {
        expect(args).toMatchObject({ host_key: 'codex', account_ref: 'b', expected_revision: 0 })
        return json({ data: { account_ref: 'b', revision: 1 } })
      }
      if (String(url).includes('subscriptions')) {
        if (quotaReads++ === 0) return new Promise<Response>(resolve => { finishOldRead = resolve })
        return json({ checked_at: new Date().toISOString(), readings: { codex: { plan: 'B plan', meters: [] } }, selections: { codex: { account_ref: 'b', revision: 1 } } })
      }
      return json(inventory())
    }) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings.codex = { plan: 'A plan', meters: [{ scope: 'Weekly', remaining_percent: 0, resets_at: null }] }
    const heldRead = store.load(true)
    const wrapper = panel()
    try {
      await flushPromises()
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('listAccounts'))).toHaveLength(1)
      expect(wrapper.get('li[aria-label="Antigravity"]').find('[aria-haspopup="menu"]').exists()).toBe(false)
      const trigger = wrapper.get('button[aria-label="Codex account: first@example.com"]')
      await trigger.trigger('click')
      expect(new DOMWrapper(document.body).get('[role="menu"]').text()).toContain('Current')
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown' }))
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }))
      await flushPromises()
      expect(wrapper.get('button[aria-label="Codex account: second-long-account-email@example.com"]').attributes('title')).toBe(b.email)
      expect(new DOMWrapper(document.body).find('[role="menu"]').exists()).toBe(false)
      expect(store.subscriptions.readings.codex?.plan).toBe('B plan')
      finishOldRead(json({ checked_at: new Date().toISOString(), readings: { codex: { plan: 'Stale A plan', meters: [] } }, selections: { codex: { account_ref: 'a', revision: 0 } } }))
      await heldRead
      expect(store.subscriptions.readings.codex?.plan).toBe('B plan')
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('hostMcp.status'))).toHaveLength(0)
    } finally { wrapper.unmount() }
  })

  it.each([['codex', 'Codex'], ['claude-code', 'Claude Code'], ['grok', 'Grok Build']])('retains the old %s selection and quota when native activation fails', async (host, name) => {
    globalThis.fetch = vi.fn(async url => String(url).includes('selectAccount')
      ? json({ detail: 'Native activation failed' }, 400) : json(inventory([a, b], 'a', host))) as typeof fetch
    const store = useHomeSubscriptions()
    store.subscriptions.readings[host] = { plan: 'A plan', meters: [] }
    const wrapper = panel()
    try {
      await flushPromises()
      await wrapper.get(`[aria-label="${name} account: first@example.com"]`).trigger('click')
      await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text().includes(b.email))!.trigger('click')
      await flushPromises()
      expect(wrapper.find(`[aria-label="${name} account: first@example.com"]`).exists()).toBe(true)
      expect(wrapper.get('[role="alert"]').text()).toContain('Native activation failed')
      expect(store.subscriptions.readings[host]?.plan).toBe('A plan')
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('subscriptions'))).toBe(false)
      expect(useToastsStore().items).toHaveLength(0)
      expect(wrapper.get<HTMLButtonElement>(`[aria-label="${name} account: first@example.com"]`).element.disabled).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('adopts current identity once and cancels bounded enrollment through the native operation', async () => {
    const enrollment = { enrollment_ref: 'enrollment', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) return json({ data: a })
      if (String(url).includes('addAccount')) return json({ data: enrollment })
      if (String(url).includes('cancelAccountEnrollment')) return json({ data: { ...enrollment, status: 'cancelled' } })
      return json(inventory([], null))
    }) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      expect(wrapper.find('[aria-label="Codex account: first@example.com"]').exists()).toBe(true)
      await wrapper.get('[aria-label="Codex account: first@example.com"]').trigger('click')
      await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text() === 'Add account')!.trigger('click')
      await flushPromises()
      expect(document.body.textContent).toContain('Complete sign-in in the native browser')
      const cancel = [...document.querySelectorAll('button')].find(button => button.textContent?.trim() === 'Cancel')!
      cancel.click(); await flushPromises()
      expect(document.querySelector('[role="dialog"]')).toBeNull()
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('adoptAccount'))).toHaveLength(1)
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('cancelAccountEnrollment'))).toHaveLength(1)
    } finally { wrapper.unmount() }
  })

  it('allows first sign-in without a native identity and polls only while enrollment is pending', async () => {
    vi.useFakeTimers()
    let enrolled = false
    const enrollment = { enrollment_ref: 'enrollment', status: 'pending', expires_at: new Date(Date.now() + 900_000).toISOString() }
    globalThis.fetch = vi.fn(async url => {
      if (String(url).includes('adoptAccount')) return json({ detail: 'Identity unverified', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }, 400)
      if (String(url).includes('addAccount')) return json({ data: enrollment })
      if (String(url).includes('completeAccountEnrollment')) { enrolled = true; return json({ data: { ...enrollment, status: 'enrolled', account_ref: 'a' } }) }
      return json(inventory(enrolled ? [a] : [], null))
    }) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      await wrapper.get('[aria-label="Codex account: Choose account"]').trigger('click')
      await new DOMWrapper(document.body).findAll('[role="menuitem"]').find(item => item.text() === 'Add account')!.trigger('click')
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2000); await flushPromises()
      expect(document.body.textContent).toContain('Account added.')
      expect(wrapper.find('[aria-label="Codex account: Choose account"]').exists()).toBe(true)
      await vi.advanceTimersByTimeAsync(10_000); await flushPromises()
      expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('completeAccountEnrollment'))).toHaveLength(1)
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('selectAccount'))).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('does not infer native selection from a single saved account', async () => {
    globalThis.fetch = vi.fn(async url => String(url).includes('adoptAccount')
      ? json({ detail: 'Identity unverified', data: { code: 'identity_unverified', identity_status: 'needs_sign_in' } }, 400)
      : json(inventory([a], null))) as typeof fetch
    const wrapper = panel()
    try {
      await flushPromises()
      expect(wrapper.find('[aria-label="Codex account: Choose account"]').exists()).toBe(true)
      await wrapper.get('[aria-label="Codex account: Choose account"]').trigger('click')
      expect(new DOMWrapper(document.body).get('[role="menu"]').text()).toContain(a.email)
      expect(new DOMWrapper(document.body).get('[role="menu"]').text()).not.toContain('Current')
    } finally { wrapper.unmount() }
  })
})
