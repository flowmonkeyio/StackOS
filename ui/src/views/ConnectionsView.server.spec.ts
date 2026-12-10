import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { apiFetch } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { useAuthStore } from '@/stores/auth'
import ConnectionsView from './ConnectionsView.vue'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/client', async (original) => ({
  ...(await original<typeof import('@/lib/client')>()),
  apiFetch: vi.fn(),
}))

const CONN_ID = '11111111-1111-4111-8111-111111111111'

beforeEach(() => {
  vi.mocked(callOperation).mockReset()
  vi.mocked(apiFetch).mockReset()
  vi.mocked(apiFetch).mockImplementation(async (path) => {
    const url = String(path)
    if (url.includes('/connections/accounts')) {
      return {
        project_id: 7,
        provider_key: null,
        providers: [],
        accounts: [],
      } as never
    }
    if (url.includes('/auth/accounts')) {
      return {
        project_id: null,
        provider_key: null,
        providers: [],
        accounts: [],
      } as never
    }
    return {} as never
  })
  vi.mocked(callOperation).mockImplementation(async (name) => {
    if (name === 'localRuntime.list') {
      return {
        items: [
          {
            project_id: 7,
            connection_id: CONN_ID,
            status: 'authorized',
            connection_state: 'connected',
            unresolved_tasks: [],
          },
        ],
      } as never
    }
    throw new Error(`Unexpected standalone operation in server mode: ${name}`)
  })
})

afterEach(() => {
  document.body.innerHTML = ''
  vi.restoreAllMocks()
})

describe('ConnectionsView server mode', () => {
  it('shows only Services and Computers tabs, skips communication/ingress queries, and uses server custody copy', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.mode = 'server'
    auth.state = { kind: 'ready' }
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/connections', component: ConnectionsView }],
    })
    await router.push('/projects/7/connections?section=bots')
    await router.isReady()

    const wrapper = mount(ConnectionsView, {
      global: { plugins: [pinia, router], stubs: { teleport: true } },
    })
    await flushPromises()
    try {
      // Zero communication* or ingressEndpoint.status queries fired; single shared localRuntime.list call.
      const ops = vi.mocked(callOperation).mock.calls.map(([name]) => name)
      expect(ops).toEqual(['localRuntime.list'])

      // Truthful server custody copy replaces local-daemon / TDLib copy.
      expect(wrapper.text()).toContain('stored on the StackOS server')
      expect(wrapper.text()).not.toContain('local daemon')
      expect(wrapper.text()).not.toContain('TDLib')

      // Only Services and Computers tabs exist.
      const navButtons = wrapper.findAll('nav[aria-label="Connection sections"] button')
      expect(navButtons.map((b) => b.text())).toEqual(['Services0', 'Computers1'])
      expect(wrapper.text()).toContain('1 authorized')

      // Switching to Computers reveals the shared ComputerConnection panel without a duplicate list call.
      await navButtons[1]!.trigger('click')
      await flushPromises()
      expect(wrapper.get('[aria-label="Local computer"]').text()).toContain('Computer authorized.')
      expect(vi.mocked(callOperation)).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })
})
