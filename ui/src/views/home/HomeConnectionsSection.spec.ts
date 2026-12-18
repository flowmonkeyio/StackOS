import { afterEach, describe, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { ApiError, apiFetch } from '@/lib/client'
import AccountInspector from '../accounts/AccountInspector.vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { SchemaAccountOut } from '@/api'
import HomeConnectionsSection from './HomeConnectionsSection.vue'

vi.mock('@/lib/client', async original => ({ ...await original<object>(), apiFetch: vi.fn() }))
vi.mock('@/lib/operations', () => ({ callOperation: vi.fn(async () => ({ uses: [] })) }))

function account(id: number, overrides: Partial<SchemaAccountOut> = {}): SchemaAccountOut {
  return { credential_id: id, credential_ref: `credential_${id}`, provider_key: 'telegram',
    display_name: 'Operations', status: 'connected', setup_required: false, auth_type: 'token',
    auth_method_key: 'bot', scopes: [], expires_at: null, revoked_at: null, last_tested_at: null,
    ...overrides }
}

async function render(props: { accounts: SchemaAccountOut[]; loading: boolean; error?: string; projectId?: number }) {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/accounts', component: { template: '<div>Accounts owner</div>' } },
    { path: '/projects/:id/connections', component: { template: '<div>Project connections owner</div>' } },
  ] })
  await router.push('/')
  const wrapper = mount(HomeConnectionsSection, { props, global: { plugins: [router, createPinia()], stubs: { teleport: true } } })
  return { wrapper, router }
}

afterEach(() => { vi.useRealTimers() })

describe('HomeConnectionsSection', () => {
  it.each([403, 503])('keeps a failed global inspection local on HTTP %s and retries without exposing stale details', async code => {
    vi.mocked(apiFetch).mockReset().mockRejectedValueOnce(new ApiError('Inventory unavailable', code, {}))
      .mockResolvedValue({ accounts: [account(8)], providers: [] })
    const { wrapper } = await render({ accounts: [account(8)], loading: false })
    try {
      await wrapper.get('.tool-row').trigger('click')
      await flushPromises()
      const panel = wrapper.get('[role="dialog"]')
      expect(panel.text()).toContain('Inventory unavailable')
      expect(panel.get('h2').text()).toBe('Account details')
      expect(panel.text()).not.toMatch(/Unknown|Account overview|Operations/)
      expect(panel.find('input').exists()).toBe(false)
      await panel.findAll('button').find(item => item.text() === 'Retry')!.trigger('click')
      await flushPromises()
      expect(vi.mocked(apiFetch).mock.calls.map(([url]) => url)).toEqual(['/api/v1/auth/accounts', '/api/v1/auth/accounts'])
      expect(wrapper.get('[role="dialog"]').text()).not.toContain('Inventory unavailable')
      expect(wrapper.get('[role="dialog"]').text()).toContain('Operations')
    } finally { wrapper.unmount() }
  })
  it.each([undefined, 7])('requests the full inspector in scope %s only for the selected account and retires a lost identity', async projectId => {
    vi.mocked(apiFetch).mockReset()
    const accounts = Array.from({ length: 8 }, (_, index) => account(index + 1))
    vi.mocked(apiFetch).mockResolvedValue({ accounts, providers: [] })
    const { wrapper } = await render({ accounts, loading: false, projectId })
    try {
      expect(apiFetch).not.toHaveBeenCalled()
      expect(wrapper.findAll('li')).toHaveLength(6)
      await wrapper.get('button[aria-expanded="false"]').trigger('click')
      await wrapper.findAll('li button')[7]!.trigger('click')
      await flushPromises()
      const inspector = wrapper.getComponent(AccountInspector)
      expect(inspector.props()).toMatchObject({ accountRef: 'credential_8', projectId })
      expect(apiFetch).toHaveBeenCalledWith('/api/v1/auth/accounts')
      if (projectId) expect(apiFetch).toHaveBeenCalledWith('/api/v1/projects/7/connections/accounts')
      else expect(apiFetch).toHaveBeenCalledTimes(1)
      inspector.vm.$emit('updated')
      expect(wrapper.emitted('refresh')).toHaveLength(1)
      await wrapper.setProps({ loading: true })
      expect(wrapper.getComponent(AccountInspector).vm.$el).toBe(inspector.vm.$el)
      await wrapper.setProps(projectId ? { projectId: 4 } : { accounts: [], error: 'Denied' })
      expect(wrapper.findComponent(AccountInspector).exists()).toBe(false)
      await wrapper.setProps({ accounts, projectId })
      expect(wrapper.findComponent(AccountInspector).exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('retains the tested account trigger when its recovered status would move it below the first six', async () => {
    const accounts = Array.from({ length: 7 }, (_, index) => account(index + 1))
    const failed = account(8, { last_test: { ok: false } as SchemaAccountOut['last_test'] })
    const { wrapper } = await render({ accounts: [...accounts, failed], loading: false })
    try {
      const first = wrapper.get('li button')
      expect(first.text()).toContain('Test failed')
      await wrapper.setProps({ accounts: [...accounts, account(8)] })
      expect(wrapper.get('li button').element).toBe(first.element)
      expect(first.text()).toContain('Connected')
      await wrapper.setProps({ accounts: [], error: 'Access lost' })
      await wrapper.setProps({ accounts: [...accounts, account(8)], error: undefined })
      expect(wrapper.get('li button').text()).toContain('#1')
    } finally { wrapper.unmount() }
  })
  it('retains the focused directory node during refresh and keeps accepted empty distinct', async () => {
    const { wrapper } = await render({ accounts: [account(1)], loading: false })
    try {
      const node = wrapper.get('li').element
      const actions = wrapper.get('.ui-section-header a').element.parentElement!
      const count = actions.childElementCount
      await wrapper.setProps({ loading: true })
      expect(actions.childElementCount).toBe(count)
      expect(wrapper.get('[role="status"]').text()).toContain('Refreshing')
      expect(wrapper.get('.ui-section-header a').text()).toBe('Manage connections')
      expect(wrapper.get('li').element).toBe(node)
      expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
      await wrapper.setProps({ accounts: [], loaded: true })
      expect(wrapper.text()).toContain('No Accounts are connected.')
      expect(wrapper.find('ul').exists()).toBe(false)
      await wrapper.setProps({ loaded: false, error: 'Accounts unavailable' })
      expect(wrapper.get('[role="alert"]').text()).toContain('Accounts unavailable')
      expect(wrapper.get('[role="alert"] button').attributes('aria-busy')).toBe('true')
      expect(wrapper.find('.ui-skeleton').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })
  it('retains every account and exposes duplicate identity and full status on keyboard focus', async () => {
    const { wrapper } = await render({ accounts: [account(11), account(12), account(13, { display_name: 'Personal' })], loading: false })
    try {
      expect(wrapper.findAll('li')).toHaveLength(3)
      expect(wrapper.findAll('li').map(row => row.text())).toEqual([
        'Operations · #11TelegramConnected', 'Operations · #12TelegramConnected', 'PersonalTelegramConnected',
      ])
      expect(wrapper.findAll('.tool-state').map(state => state.text())).toEqual(['Connected', 'Connected', 'Connected'])
      expect(wrapper.find('[data-kind="connection"]').exists()).toBe(false)
      vi.useFakeTimers()
      await wrapper.get('li button').trigger('focusin')
      await vi.advanceTimersByTimeAsync(350)
      expect(wrapper.get('[role="tooltip"]').text()).toBe('Telegram · Operations · #11 · Connected')
    } finally { wrapper.unmount() }
  })

  it('preserves failed tests, setup, expired, revoked, disconnected and unknown state truth', async () => {
    const { wrapper } = await render({ accounts: [
      account(1, { last_test: { ok: false } as SchemaAccountOut['last_test'] }),
      account(2, { setup_required: true }), account(3, { status: 'expired' }),
      account(4, { status: 'revoked' }), account(5, { status: 'disconnected' }),
      account(6, { status: 'unavailable' }),
    ], loading: false })
    try {
      expect(wrapper.findAll('.tool-state').map(state => state.text()))
        .toEqual(['Test failed', 'Setup needed', 'Expired', 'Revoked', 'Disconnected', 'Unavailable'])
      expect(wrapper.get('.tool-state').classes()).toContain('text-danger-fg')
      expect(wrapper.findAll('.tool-state')[1]!.classes()).toContain('text-warning-fg')
    } finally { wrapper.unmount() }
  })

  it.each([undefined, 7])('keeps empty/error/loading distinct and routes management in scope %s', async projectId => {
    const { wrapper, router } = await render({ accounts: [], loading: true, projectId })
    try {
      expect(wrapper.text()).not.toContain('No Accounts')
      await wrapper.setProps({ loading: false })
      expect(wrapper.text()).toContain(projectId ? 'No Accounts are attached to this project.' : 'No Accounts are connected.')
      await wrapper.setProps({ error: 'Connections unavailable' })
      expect(wrapper.text()).toContain('Connections unavailable')
      expect(wrapper.text()).not.toContain('No Accounts')
      await wrapper.get('a').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe(projectId ? '/projects/7/connections?section=services' : '/accounts')
    } finally { wrapper.unmount() }
  })
})
