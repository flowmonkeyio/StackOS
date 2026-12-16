import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import App from './App.vue'
import { useProjectsStore } from './stores/projects'
import AccountsView from './views/AccountsView.vue'
import ConnectionsView from './views/ConnectionsView.vue'
import FinanceView from './views/FinanceView.vue'
import PluginsView from './views/PluginsView.vue'
import { plugin } from './views/plugin-domain/testSupport'
import { json } from './views/connections/connectionsViewTestSupport'

const status = '/api/v1/operations/finance.status/call'
const accounts = '/api/v1/auth/accounts'
const discovery = '/api/v1/plugins?project_id=1&compact=true'
const project = {
  id: 1, order_index: 0, name: 'Primary', slug: 'primary', domain: 'primary.test', is_active: true,
  niche: null, locale: 'en-US', schedule_json: null, created_at: '2026-01-01', updated_at: '2026-01-01',
}

async function open(path: string, held: string) {
  const pinia = createPinia()
  const projects = useProjectsStore(pinia)
  projects.items = [project]
  projects.setActiveProjectId(1)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/accounts', component: AccountsView },
      { path: '/auth-error', name: 'auth-error', component: { template: '<div>Connection recovery</div>' } },
      { path: '/projects/:id/connections', component: ConnectionsView },
      { path: '/projects/:id/finance', component: FinanceView },
      { path: '/projects/:id/plugins', component: PluginsView },
      { path: '/projects/:id/tasks', component: { template: '<div>Work</div>' } },
    ],
  })
  await router.push(path)
  const requests: string[] = []
  let release!: (value: Response) => void
  const pending = new Promise<Response>(resolve => { release = resolve })
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    requests.push(input)
    if (input === held) return pending
    if (input === discovery) return json([plugin()])
    if (input.startsWith('/api/v1/projects?')) return json({ items: [project], next_cursor: null, total_estimate: 1 })
    if (input.endsWith('/connections/accounts')) return json({ project_id: 1, providers: [], accounts: [] })
    if (input.includes('/operations/')) return json({ items: [], next_cursor: null })
    return json([])
  }))
  const wrapper = mount(App, { global: { plugins: [router, pinia], stubs: { DesktopUpdatePrompt: true } } })
  await flushPromises()
  return { wrapper, router, requests, release }
}

describe('initial desktop navigation', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('does not load the hidden navigation during connection recovery with a retained selection', async () => {
    const { requests, wrapper } = await open('/auth-error', discovery)
    try {
      expect(wrapper.text()).toContain('Connection recovery')
      expect(requests).toEqual([])
    } finally { wrapper.unmount() }
  })

  it.each(['/projects/1/finance', '/accounts', '/projects/1/connections'])(
    'lets %s initialize local metadata before requesting enabled pages',
    async path => {
      const first = path.endsWith('/finance') ? status : accounts
      const { requests, release, wrapper } = await open(path, first)
      try {
        expect(requests.filter(url => url === first || url === discovery)).toEqual([first])
        expect(wrapper.get('#enabled-plugins').text()).toContain('Loading enabled plugins')
        release(first === status
          ? json({ detail: 'Not enabled', data: { finance_code: 'plugin_not_enabled' } }, 403)
          : json({ providers: [], accounts: [] }))
        await flushPromises()
        expect(requests.filter(url => url === first || url === discovery)).toEqual([first, discovery])
        expect(wrapper.find('a[href="/projects/1/plugins/engineering"]').exists()).toBe(true)
        if (first === status) expect(wrapper.find('[data-test="enable-finance"]').exists()).toBe(true)
        expect(requests.some(url => url.includes('plugin.enable'))).toBe(false)
      } finally { wrapper.unmount() }
    },
  )

  it('shares a cold Plugins request with the page and never restores late links after a project switch', async () => {
    const { router, requests, release, wrapper } = await open('/projects/1/plugins', discovery)
    try {
      expect(requests.filter(url => url.includes('/plugins?'))).toEqual([discovery])
      await router.push('/projects/2/tasks')
      await flushPromises()
      release(json([plugin()]))
      await flushPromises()
      expect(requests.filter(url => url.includes('/plugins?'))).toEqual([discovery, discovery.replace('project_id=1', 'project_id=2')])
      expect(wrapper.get('#enabled-plugins').text()).toContain('No enabled plugin pages')
      expect(wrapper.find('a[href="/projects/1/plugins/engineering"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })
})
