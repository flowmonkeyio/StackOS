// @vitest-environment node

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { useIntegrationAvailability } from '../useIntegrationAvailability'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))

const itemA = {
  plugin_slug: 'utils',
  provider_key: 'firecrawl',
  state: 'connected',
  executable_action_count: 4,
  total_action_count: 4,
  hidden_action_count: 0,
}

const itemB = {
  plugin_slug: 'seo',
  provider_key: 'ahrefs',
  state: 'not_connected',
  executable_action_count: 0,
  total_action_count: 2,
  hidden_action_count: 1,
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('useIntegrationAvailability loading continuity & authority fencing', () => {
  beforeEach(() => vi.resetAllMocks())

  it('preserves existing items while refreshing the same project and during transient errors', async () => {
    vi.mocked(callOperation).mockResolvedValueOnce({ project_id: 5, items: [itemA] })
    const inventory = useIntegrationAvailability()
    await inventory.refresh(5)
    expect(inventory.items.value).toEqual([itemA])

    const pending = deferred<unknown>()
    vi.mocked(callOperation).mockReturnValueOnce(pending.promise)
    const refreshPromise = inventory.refresh(5)
    expect(inventory.loading.value).toBe(true)
    expect(inventory.items.value).toEqual([itemA])

    pending.reject(new ApiError('Temporary outage', 503, { detail: 'Temporary outage' }))
    await refreshPromise
    expect(inventory.error.value).toBe(true)
    expect(inventory.items.value).toEqual([itemA])
    expect(inventory.loading.value).toBe(false)
  })

  it('clears items synchronously when switching to another project or null', async () => {
    vi.mocked(callOperation).mockResolvedValueOnce({ project_id: 5, items: [itemA] })
    const inventory = useIntegrationAvailability()
    await inventory.refresh(5)
    expect(inventory.items.value).toEqual([itemA])

    const nextPending = deferred<unknown>()
    vi.mocked(callOperation).mockReturnValueOnce(nextPending.promise)
    const switchPromise = inventory.refresh(6)
    expect(inventory.items.value).toEqual([])
    expect(inventory.loading.value).toBe(true)

    nextPending.resolve({ project_id: 6, items: [itemB] })
    await switchPromise
    expect(inventory.items.value).toEqual([itemB])

    await inventory.refresh(null)
    expect(inventory.items.value).toEqual([])
    expect(inventory.loading.value).toBe(false)
  })

  it.each([401, 403, 404])('clears items immediately on HTTP %i authority loss', async (status) => {
    vi.mocked(callOperation).mockResolvedValueOnce({ project_id: 5, items: [itemA] })
    const inventory = useIntegrationAvailability()
    await inventory.refresh(5)
    expect(inventory.items.value).toEqual([itemA])

    vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Denied', status, { detail: 'Denied' }))
    await inventory.refresh(5)
    expect(inventory.items.value).toEqual([])
    expect(inventory.error.value).toBe(true)
    expect(inventory.loading.value).toBe(false)
  })
})
