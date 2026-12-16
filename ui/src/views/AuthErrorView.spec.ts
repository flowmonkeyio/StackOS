import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearAuthStore } from '@/lib/client'
import { registerAuthStoreWithClient, useAuthStore } from '@/stores/auth'
import { useProjectsStore } from '@/stores/projects'
import AuthErrorView from './AuthErrorView.vue'

function deferredResponse() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => { resolve = done })
  return { promise, resolve }
}

afterEach(() => {
  clearAuthStore()
  vi.unstubAllGlobals()
})

describe('local console recovery', () => {
  it.each([
    [undefined, '/'],
    ['//somewhere.invalid', '/'],
    ['/projects/7/tasks?view=graph#ticket', '/projects/7/tasks?view=graph#ticket'],
  ])('keeps one retry action through both checks and restores a safe destination (%s)', async (returnTo, expected) => {
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    registerAuthStoreWithClient(auth)
    auth.state = { kind: 'error', message: 'private bootstrap detail', status: 503 }
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/projects/:id/tasks', component: { template: '<div />' } },
        { path: '/auth-error', component: AuthErrorView, name: 'auth-error' },
      ],
    })
    await router.push({ path: '/auth-error', state: returnTo ? { returnTo } : {} })
    const pending = deferredResponse()
    const catalog = deferredResponse()
    const fetch = vi.fn()
      .mockReturnValueOnce(pending.promise)
      .mockReturnValueOnce(catalog.promise)
      .mockResolvedValueOnce(Response.json({ token: 'fixture-only' }))
      .mockResolvedValueOnce(Response.json({ items: [], next_cursor: null, total_estimate: 0 }))
    vi.stubGlobal('fetch', fetch)
    const wrapper = mount(AuthErrorView, { global: { plugins: [pinia, router] } })
    try {
      expect(wrapper.text()).not.toMatch(/private bootstrap|authenticat|sign in/i)
      expect(wrapper.get('img').attributes('src')).toBe('/src/assets/stackos-icon.png')
      const retry = wrapper.get('button')
      expect(retry.text()).toBe('Retry')
      await retry.trigger('click')
      await retry.trigger('click')
      expect(fetch).toHaveBeenCalledTimes(1)
      expect(retry.attributes('disabled')).toBeDefined()
      expect(retry.attributes('aria-busy')).toBe('true')
      expect(wrapper.get('[role=status]').text()).toContain('Connecting')
      pending.resolve(Response.json({ token: 'fixture-only' }))
      await flushPromises()
      expect(fetch.mock.calls[1][0]).toContain('/api/v1/projects?')
      expect(wrapper.get('button').element).toBe(retry.element)
      expect(retry.attributes('disabled')).toBeDefined()
      expect(wrapper.get('[role=status]').text()).toContain('Loading projects')
      catalog.resolve(Response.json({ detail: 'private project detail' }, { status: 503 }))
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/auth-error')
      expect(wrapper.get('h1').text()).toContain('projects')
      expect(wrapper.get('[role=alert]').text()).toContain('project list')
      expect(wrapper.text()).not.toContain('private project')
      expect(retry.attributes('disabled')).toBeUndefined()
      await retry.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe(expected)
      expect(useProjectsStore(pinia).catalogComplete).toBe(true)
      expect(fetch).toHaveBeenCalledTimes(4)
    } finally {
      wrapper.unmount()
    }
  })
})
