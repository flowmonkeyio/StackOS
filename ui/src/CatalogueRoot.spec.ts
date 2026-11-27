import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import CatalogueRoot from './CatalogueRoot.vue'
import { useAuthStore, registerAuthStoreWithClient } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import { clearAuthStore } from '@/lib/client'

afterEach(() => { vi.unstubAllGlobals(); clearAuthStore(); document.body.innerHTML = '' })
function json(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }) }
const row = (id: number, name: string) => ({ id, name, is_active: true, order_index: id })
async function setup() {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  registerAuthStoreWithClient(auth)
  await auth.bootstrap()
  const wrapper = mount(CatalogueRoot, { attachTo: document.body, global: { plugins: [pinia] } })
  await flushPromises()
  return { auth, projects: useProjectsStore(pinia), wrapper,
    click: async (label: string) => { await wrapper.findAll('button').find(b => b.text() === label)!.trigger('click'); await flushPromises() } }
}

it('uses trusted local bootstrap and paged noninteractive rows without shell readers or selection', async () => {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit) => {
    calls.push(path)
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('csrf-a')
    return path.includes('after=1')
      ? json({ items: [row(2, 'Second')], next_cursor: null, total_estimate: 2 })
      : json({ items: [row(1, 'First')], next_cursor: 1, total_estimate: 2 })
  }))
  const { auth, projects, wrapper, click } = await setup()
  expect(auth.clientMode).toBe('desktop-catalogue')
  expect(wrapper.text()).toContain('First')
  expect(wrapper.findAll('a')).toHaveLength(0)
  expect(wrapper.findAll('li button')).toHaveLength(0)
  expect(projects.activeProjectId).toBeNull()
  await click('Load more')
  expect(wrapper.findAll('li').map(li => li.text())).toEqual(['First', 'Second'])
  expect(calls).toEqual(['/api/v1/auth/ui-token', '/api/v1/auth/session', '/api/v1/projects?limit=50', '/api/v1/projects?limit=50&after=1'])
  wrapper.unmount()
})

it('clears and fences delayed old-account rows across logout and replacement', async () => {
  let resolve!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (path.endsWith('logout')) return json({ status: 'signed_out' })
    return new Promise<Response>(r => { resolve = r })
  }))
  const { auth, projects, wrapper, click } = await setup()
  expect(wrapper.text()).toContain('Loading projects')
  await click('Sign out')
  auth.userId = 'b'; auth.csrfToken = 'csrf-b'; auth.state = { kind: 'ready' }
  resolve(json({ items: [row(1, 'Private A')], next_cursor: null, total_estimate: 1 }))
  await flushPromises()
  expect(projects.items).toEqual([])
  expect(wrapper.text()).not.toContain('Private A')
  expect(projects.activeProjectId).toBeNull()
  wrapper.unmount()
})

it('renders empty, unavailable, expired and unconfirmed logout states truthfully', async () => {
  let failure = 0
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('ui-token')) return json({ detail: { code: 'sign_in_required', client_mode: 'desktop-catalogue' } }, 401)
    if (path.endsWith('session')) return json({ status: 'authenticated', user_id: 'a', environment_id: 'test', csrf_token: 'csrf-a' })
    if (failure) return json({ detail: { code: failure === 401 ? 'session_expired_or_invalid' : 'server_unavailable' } }, failure)
    return json({ items: [], next_cursor: null, total_estimate: 0 })
  }))
  const { auth, wrapper, click } = await setup()
  expect(wrapper.text()).toContain('No projects yet.')
  failure = 503
  await click('Refresh')
  expect(wrapper.text()).toContain('Could not load projects')
  await click('Sign out')
  expect(wrapper.text()).toContain('Sign-out was not confirmed')
  expect(wrapper.text()).not.toContain('No projects yet.')
  expect(auth.csrfToken).toBe('csrf-a')
  failure = 401
  await click('Refresh')
  expect(wrapper.find('input[type=password]').exists()).toBe(true)
  expect(auth.csrfToken).toBeNull()
  wrapper.unmount()
})

it('does not infer catalogue presentation from network failure', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  registerAuthStoreWithClient(auth)
  await auth.bootstrap()
  expect(auth.clientMode).toBeNull()
  expect(auth.ready).toBe(false)
})
