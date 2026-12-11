// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { createSourcePager } from '@/lib/sourcePager'
import { useRunAbort } from '@/composables/useRunAbort'
import { useAuthStore } from '@/stores/auth'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { useProjectDataStore } from '@/stores/projectData'
import { useStackOsResourcesStore } from '@/stores/stackosResources'

const ORIG_FETCH = globalThis.fetch

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

describe('store authority fencing, silent refresh, and sourcePager denial clearing', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    useRunAbort().reset()
    globalThis.fetch = ORIG_FETCH
    vi.restoreAllMocks()
  })

  it('honors { silent: true } in refreshAccounts without toggling accountsLoading', async () => {
    const pending = deferred<Response>()
    globalThis.fetch = vi.fn(() => pending.promise) as typeof fetch
    const catalog = useStackOsCatalogStore()

    const silentRead = catalog.refreshAccounts({ silent: true })
    expect(catalog.accountsLoading).toBe(false)

    pending.resolve(json({ project_id: null, provider_key: null, providers: [], accounts: [] }))
    await silentRead
    expect(catalog.accountsLoading).toBe(false)
    expect(catalog.globalAccountsStatus).not.toBeNull()
  })

  it('resets catalog, accounts, and fences in-flight refreshHomeAccounts on auth user change / sign-out', async () => {
    const auth = useAuthStore()
    auth.mode = 'server'
    auth.environmentId = 'env-1'
    auth.userId = 'user-a'
    auth.csrfToken = 'csrf-a'
    auth.state = { kind: 'ready' }

    const catalog = useStackOsCatalogStore()
    const pendingHome = deferred<Response>()
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/accounts?summary_only=true') return pendingHome.promise
      if (url.includes('/plugins?')) return json([{ slug: 'seo', enabled_for_project: true }])
      if (url === '/api/v1/auth/accounts') {
        return json({ project_id: null, provider_key: null, providers: [], accounts: [{ credential_ref: 'cred_a' }] })
      }
      return json([])
    }) as typeof fetch

    await catalog.refreshPlugins(1)
    await catalog.refreshAccounts()
    const inFlightHome = catalog.refreshHomeAccounts()
    expect(catalog.plugins).toHaveLength(1)
    expect(catalog.globalAccountsStatus?.accounts).toHaveLength(1)
    expect(catalog.homeAccountsLoading).toBe(true)

    // Switch user -> all cached catalog/account state must reset immediately
    auth.userId = 'user-b'
    auth.csrfToken = 'csrf-b'

    expect(catalog.plugins).toEqual([])
    expect(catalog.pluginProjectId).toBeNull()
    expect(catalog.globalAccountsStatus).toBeNull()
    expect(catalog.homeAccounts).toEqual([])
    expect(catalog.homeAccountsLoading).toBe(false)

    // Late resolution from user-a must be fenced out
    pendingHome.resolve(json({ project_id: null, provider_key: null, providers: [], accounts: [{ credential_ref: 'cred_a_stale' }] }))
    await inFlightHome
    expect(catalog.homeAccounts).toEqual([])
    expect(catalog.homeAccountsLoaded).toBe(false)
  })

  it.each([401, 403, 404])('clears sourcePager items and cursor immediately on HTTP %i denial', async (status) => {
    globalThis.fetch = vi.fn(async () =>
      json({ items: [{ id: 1, title: 'Secret' }], next_cursor: 10, total_estimate: 25 }),
    ) as typeof fetch
    const pager = createSourcePager<{ id: number; title: string }>((id) => `/api/v1/projects/${id}/learnings`)
    await pager.refresh(1)
    expect(pager.items.value).toHaveLength(1)
    expect(pager.page.next_cursor).toBe(10)

    globalThis.fetch = vi.fn(async () => json({ detail: 'Revoked' }, status)) as typeof fetch
    await pager.refresh(1)
    expect(pager.items.value).toEqual([])
    expect(pager.page.next_cursor).toBeNull()
    expect(pager.page.loaded).toBe(false)
    expect(pager.page.error).toContain('Revoked')
  })

  it('resets stackosResources and projectData caches when auth user/session changes', async () => {
    const auth = useAuthStore()
    auth.mode = 'server'
    auth.environmentId = 'env-1'
    auth.userId = 'user-a'
    auth.csrfToken = 'csrf-a'
    auth.state = { kind: 'ready' }

    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url.includes('/resources?')) return json([{ id: 1, key: 'r1' }])
      return json({ items: [{ id: 10 }], next_cursor: 20, total_estimate: 20 })
    }) as typeof fetch

    const resources = useStackOsResourcesStore()
    const projectData = useProjectDataStore()

    await resources.refresh(1)
    await projectData.refreshSource(1, 'learnings')
    expect(resources.resources).toHaveLength(1)
    expect(resources.records).toHaveLength(1)
    expect(projectData.learnings).toHaveLength(1)

    // Sign out / switch user clears both stores synchronously
    auth.expire()

    expect(resources.resources).toEqual([])
    expect(resources.records).toEqual([])
    expect(resources.artifacts).toEqual([])
    expect(resources.currentProjectId).toBeNull()
    expect(projectData.learnings).toEqual([])
    expect(projectData.currentProjectId).toBeNull()
  })

  it('preserves plugins, stackosResources, projectData, and in-flight reads/aborts across same-user ready -> renewing -> ready, while resetting on sign-out and user switch', async () => {
    const auth = useAuthStore()
    auth.mode = 'server'
    auth.environmentId = 'env-1'
    auth.userId = 'user-a'
    auth.csrfToken = 'csrf-a'
    auth.state = { kind: 'ready' }

    const pendingHome = deferred<Response>()
    const pendingAbort = deferred<Response>()
    const pendingRefresh = deferred<Response>()
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input)
      if (url === '/api/v1/auth/refresh') return pendingRefresh.promise
      if (url === '/api/v1/auth/accounts?summary_only=true') return pendingHome.promise
      if (url.endsWith('/operations/runPlan.abort/call')) return pendingAbort.promise
      if (url.includes('/plugins?')) return json([{ slug: 'seo', enabled_for_project: true }])
      if (url.includes('/resources?')) return json([{ id: 1, key: 'r1' }])
      return json({ items: [{ id: 10 }], next_cursor: 20, total_estimate: 20 })
    }) as typeof fetch

    const catalog = useStackOsCatalogStore()
    const resources = useStackOsResourcesStore()
    const projectData = useProjectDataStore()
    const runAbort = useRunAbort()

    await catalog.refreshPlugins(1)
    await resources.refresh(1)
    await projectData.refreshSource(1, 'learnings')
    const inFlightHome = catalog.refreshHomeAccounts()
    runAbort.show(
      { projectId: 1, runPlanId: 42, title: 'Workflow run', status: 'in-progress', automated: true },
      () => {},
    )
    const inFlightAbort = runAbort.abort()

    // Silent token renewal: ready -> renewing -> ready for the same user must NOT clear or fence
    const renewal = auth.refreshSession()
    expect(auth.state.kind).toBe('renewing')
    expect(auth.hasActiveSession).toBe(true)
    expect(catalog.plugins).toHaveLength(1)
    expect(catalog.pluginProjectId).toBe(1)
    expect(resources.resources).toHaveLength(1)
    expect(resources.currentProjectId).toBe(1)
    expect(projectData.learnings).toHaveLength(1)
    expect(projectData.currentProjectId).toBe(1)

    pendingRefresh.resolve(json({ status: 'authenticated', csrf_token: 'csrf-a' }))
    expect(await renewal).toBe(true)
    expect(auth.state.kind).toBe('ready')
    pendingHome.resolve(json({ project_id: null, provider_key: null, providers: [], accounts: [{ credential_ref: 'cred_a' }] }))
    pendingAbort.resolve(json({ data: { cancellation: { status: 'managed_stopped' } } }))
    await inFlightHome
    expect(await inFlightAbort).toBe(true)
    expect(catalog.homeAccounts).toHaveLength(1)
    expect(catalog.homeAccountsLoaded).toBe(true)
    expect(runAbort.outcome.value).toContain('automated work stopped')

    // User switch (user-a -> user-b) MUST reset immediately
    auth.userId = 'user-b'
    auth.csrfToken = 'csrf-b'
    expect(catalog.plugins).toEqual([])
    expect(catalog.homeAccounts).toEqual([])
    expect(resources.resources).toEqual([])
    expect(resources.currentProjectId).toBeNull()
    expect(projectData.learnings).toEqual([])
    expect(projectData.currentProjectId).toBeNull()

    // Re-populate as user-b, then sign out (ready -> signed_out) -> MUST reset immediately
    await catalog.refreshPlugins(2)
    await resources.refresh(2)
    await projectData.refreshSource(2, 'learnings')
    expect(catalog.plugins).toHaveLength(1)
    expect(resources.resources).toHaveLength(1)
    expect(projectData.learnings).toHaveLength(1)

    auth.expire()
    expect(auth.state.kind).toBe('signed_out')
    expect(catalog.plugins).toEqual([])
    expect(resources.resources).toEqual([])
    expect(resources.currentProjectId).toBeNull()
    expect(projectData.learnings).toEqual([])
    expect(projectData.currentProjectId).toBeNull()
  })
})
