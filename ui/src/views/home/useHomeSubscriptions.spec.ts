import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { useHomeSubscriptions } from './useHomeSubscriptions'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))

it('shares a pending read, reuses a recent snapshot and retains dated readings only while access is valid', async () => {
  setActivePinia(createPinia())
  const store = useHomeSubscriptions()
  const snapshot = { checked_at: new Date().toISOString(), readings: { grok: { plan: 'One', meters: [{ scope: 'Weekly', remaining_percent: 0.1, resets_at: null }] } } }
  let resolve!: (value: typeof snapshot) => void
  vi.mocked(callOperation).mockReturnValueOnce(new Promise(done => { resolve = done }))
  const entered = store.load()
  const refreshed = store.load(true)
  expect(callOperation).toHaveBeenCalledTimes(1)
  resolve(snapshot)
  await Promise.all([entered, refreshed])
  expect(store.subscriptions).toEqual({ ...snapshot, loading: false, failed: false })
  await useHomeSubscriptions().load()
  expect(callOperation).toHaveBeenCalledTimes(1)
  vi.mocked(callOperation).mockRejectedValueOnce(new Error('offline'))
  await store.load(true)
  expect(store.subscriptions).toEqual({ ...snapshot, loading: false, failed: true })
  vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Denied', 403, {}))
  await store.load()
  expect(callOperation).toHaveBeenCalledTimes(3)
  expect(store.subscriptions).toEqual({ checked_at: null, readings: {}, loading: false, failed: true })
})

it('discards a held old-account read after a successful selection and checks snapshot identity', async () => {
  setActivePinia(createPinia())
  vi.mocked(callOperation).mockReset()
  const store = useHomeSubscriptions()
  const at = new Date().toISOString()
  let finish!: (value: unknown) => void
  vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const old = store.load()
  const reading = { plan: 'B', meters: [] }
  vi.mocked(callOperation).mockResolvedValueOnce({ checked_at: at, readings: { codex: reading }, selections: { codex: { account_ref: 'b', revision: 2 } } })
  await store.accountChanged('codex', { account_ref: 'b', revision: 2 })
  finish({ checked_at: at, readings: { codex: { plan: 'A', meters: [] } } })
  await old
  expect(store.subscriptions.readings.codex).toEqual(reading)
  vi.mocked(callOperation).mockResolvedValueOnce({ checked_at: at, readings: { codex: reading }, selections: { codex: { account_ref: 'a', revision: 1 } } })
  await store.load(true)
  expect(store.subscriptions.readings.codex).toBeNull()
})

it('keeps healthy selected siblings visible when a damaged profile has no resolved selection', async () => {
  setActivePinia(createPinia())
  vi.mocked(callOperation).mockReset()
  const store = useHomeSubscriptions()
  const checked_at = new Date().toISOString()
  const reading = { plan: 'Selected Codex quota', meters: [{ scope: 'Weekly', remaining_percent: 37, resets_at: null }] }
  const selections = { codex: { account_ref: 'codex-account', revision: 1 } }
  const snapshot = { checked_at, readings: { codex: reading, grok: null }, selections }
  vi.mocked(callOperation).mockResolvedValue(snapshot)
  await store.accountChanged('codex', selections.codex)
  await store.accountChanged('grok', { account_ref: 'damaged-grok-account', revision: 1 })
  expect(store.subscriptions).toEqual({ checked_at, readings: snapshot.readings, loading: false, failed: false })
})

it('hides a previous revision immediately while retaining its layout and healthy siblings', async () => {
  setActivePinia(createPinia())
  vi.mocked(callOperation).mockReset()
  const store = useHomeSubscriptions()
  const snapshot = {
    checked_at: new Date().toISOString(),
    readings: {
      codex: { plan: 'Earlier', meters: [{ scope: 'Weekly', remaining_percent: 17, resets_at: null }] },
      grok: { plan: 'Still current', meters: [] },
    },
    selections: { codex: { account_ref: 'a', revision: 1 } },
  }
  vi.mocked(callOperation).mockResolvedValueOnce(snapshot)
  await store.load()
  let finish!: (value: unknown) => void
  vi.mocked(callOperation).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const attempt = store.load(true)
  expect(store.reconcile('codex', { account_ref: 'a', revision: 2 })).toBe(true)
  expect(store.subscriptions.readings.codex).toBeNull()
  expect(store.subscriptions.readings.grok).toEqual(snapshot.readings.grok)
  expect(store.subscriptions.pendingWindows).toEqual({ codex: 1 })
  vi.mocked(callOperation).mockRejectedValueOnce(new Error('Offline'))
  await store.load(true)
  finish(snapshot)
  await attempt
  expect(store.subscriptions.failed).toBe(true)
  expect(store.subscriptions.readings.codex).toBeNull()
  expect(store.subscriptions.readings.grok?.plan).toBe('Still current')
  expect(store.subscriptions.pendingWindows).toBeUndefined()
})

it('reveals a fresh changed-account reading only after its inventory identity catches up', async () => {
  setActivePinia(createPinia())
  const store = useHomeSubscriptions()
  const selected = (account_ref: string, revision: number) => ({ account_ref, revision })
  const fresh = selected('b', 2)
  store.reconcile('codex', selected('a', 1))
  vi.mocked(callOperation).mockReset().mockResolvedValueOnce({
    checked_at: new Date().toISOString(), selections: { codex: fresh },
    readings: { codex: { plan: 'Changed', meters: [] } },
  })
  await store.load()
  expect(store.subscriptions.readings.codex).toBeNull()
  expect(store.reconcile('codex', fresh)).toBe(false)
  expect(store.subscriptions.readings.codex?.plan).toBe('Changed')
  expect(callOperation).toHaveBeenCalledOnce()
})
