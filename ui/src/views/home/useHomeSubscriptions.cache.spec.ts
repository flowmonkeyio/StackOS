import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { SchemaHostSubscriptionsOut } from '@/api'
import { useHomeSubscriptions } from './useHomeSubscriptions'

const key = 'stackos:home-subscriptions'
const measured = '2026-01-02T02:00:00.123456Z'
const updated = '2026-01-02T02:00:10Z'
const a = { account_ref: 'f12ace10-dead-4101-badc-f00000000000', revision: 3 }
const b = { account_ref: 'a0000000-2000-4000-b000-000000000000', revision: 4 }
const native = { account_ref: null, revision: 0 }
const weekly = { scope: 'Weekly', remaining_percent: 0.1, resets_at: '2026-01-02T02:00:02.601357+00:00' }
const shared = { scope: 'Claude and GPT models · Weekly', remaining_percent: 0, resets_at: null }
const sample: SchemaHostSubscriptionsOut = {
  checked_at: measured,
  readings: {
    codex: { plan: 'Pro', meters: [weekly] },
    antigravity: { plan: null, meters: [shared, { ...weekly, scope: 'Gemini models · Weekly' }] },
  },
  selections: { codex: a, antigravity: native },
}

const request = vi.fn<typeof fetch>()
const fresh = () => useHomeSubscriptions(createPinia())
const reply = (body: unknown, status = 200) => request.mockResolvedValueOnce(Response.json(body, { status }))
function hold() {
  let finish!: (value: Response) => void
  request.mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve }))
  return (body: unknown) => finish(Response.json(body))
}
async function seed() {
  const store = fresh()
  reply(sample)
  await store.load()
  return store
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(updated))
  vi.stubGlobal('fetch', request.mockReset())
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  window.localStorage.removeItem(key)
})

it('shows a dated reading before the first probe, even after reset, then replaces it in both pages', async () => {
  await seed()
  const pinia = createPinia()
  const overview = useHomeSubscriptions(pinia)
  expect(overview.subscriptions).toMatchObject({
    loading: true, checked_at: measured, previousAt: { codex: measured, antigravity: measured },
    readings: { codex: { plan: null, meters: [weekly] }, antigravity: sample.readings.antigravity },
  })
  expect(request).toHaveBeenCalledOnce()
  const finish = hold()
  const loading = overview.load()
  const home = useHomeSubscriptions(pinia)
  const second = home.load(true)
  expect(request).toHaveBeenCalledTimes(2)
  expect(request.mock.calls[1]?.[0]).toBe('/api/v1/operations/hostMcp.subscriptions/call')
  expect(JSON.parse(String(request.mock.calls[1]?.[1]?.body))).toEqual({ arguments: { response_mode: 'raw' } })
  expect(home.subscriptions.readings.codex?.meters).toEqual([weekly])
  const meters = [{ ...weekly, remaining_percent: 100, resets_at: null }]
  finish({ ...sample, checked_at: updated, readings: { codex: { plan: 'Pro', meters } } })
  await Promise.all([loading, second])
  expect(home.subscriptions).toEqual({
    loading: false, failed: false, checked_at: updated, readings: { codex: { plan: 'Pro', meters } },
  })
  expect(fresh().subscriptions.readings).toEqual({ codex: { plan: null, meters } })
  await home.load()
  expect(request).toHaveBeenCalledTimes(2)
})

it('retains only an explicitly null reading with the same resolved selection and its own original timestamp', async () => {
  const store = await seed()
  const successful = { plan: null, meters: [{ ...shared, remaining_percent: 72 }] }
  const partial = { ...sample, checked_at: updated, readings: { codex: null, antigravity: successful } }
  reply(partial)
  await store.load(true)
  expect(store.subscriptions).toMatchObject({
    checked_at: updated, previousAt: { codex: measured },
    readings: { codex: { meters: [weekly] }, antigravity: successful },
  })
  const restart = fresh()
  expect(restart.subscriptions).toMatchObject({ previousAt: { codex: measured, antigravity: updated } })
  reply(partial)
  await restart.load()
  expect(restart.subscriptions).toMatchObject({ previousAt: { codex: measured } })
  reply({ ...partial, selections: { codex: b } })
  await restart.load(true)
  expect(restart.subscriptions.readings.codex).toBeNull()
  expect(fresh().subscriptions.readings).toEqual({})
})

it('persists just the measured fields and opaque selection for known tools, with no response or profile details', async () => {
  const extra = { email: 'private@example.test', profile: 'private profile', token: 'private token', message: 'private message' }
  reply({
    ...sample, ...extra,
    readings: {
      codex: { ...extra, plan: 'private plan', meters: [{ ...weekly, ...extra }] },
      'claude-code': { plan: null, meters: [shared] },
      grok: { plan: null, meters: [{ ...shared, scope: extra.email }] },
      antigravity: { plan: null, meters: [{ ...shared, scope: 'Weekly · token=private' }] },
      unknown: sample.readings.codex,
    },
    selections: { codex: { ...a, ...extra }, 'claude-code': { ...b, account_ref: extra.email }, grok: native, antigravity: native, unknown: a },
  })
  await fresh().load()
  expect(JSON.parse(window.localStorage.getItem(key)!)).toEqual({
    version: 1, hosts: { codex: { ...a, checked_at: measured, meters: [weekly] } },
  })
  expect(fresh().subscriptions.readings).toEqual({ codex: { plan: null, meters: [weekly] } })
})

it('keeps old confirmed values through transient failures and purges them on access loss or retirement', async () => {
  vi.setSystemTime(new Date('2026-12-09T15:00:00Z'))
  await seed()
  const store = fresh()
  for (const [body, status] of [[{}, 503], [{ ...sample, checked_at: '2026-02-30T01:02:03Z' }, 200], [{ ...sample, readings: [] }, 200]] as const) {
    reply(body, status)
    await store.load()
    expect(store.subscriptions).toMatchObject({ failed: true, loading: false, checked_at: measured })
    expect(fresh().subscriptions.readings.codex?.meters).toEqual([weekly])
  }
  reply({ detail: 'Denied', data: { code: 'missing_scope' } }, 422)
  await store.load()
  expect(store.subscriptions).toEqual({ loading: false, failed: true, checked_at: null, readings: {} })
  expect(window.localStorage.getItem(key)).toBeNull()
  for (const status of [401, 403, 404]) {
    await seed()
    reply({ detail: 'Denied' }, status)
    await fresh().load()
    expect(fresh().subscriptions.readings).toEqual({})
  }
  const late = await seed()
  const finish = hold()
  const pending = late.load(true)
  late.retire()
  finish(sample)
  await pending
  expect(fresh().subscriptions.readings).toEqual({})
})

it.each([b, { ...a, revision: a.revision + 1 }])('retires a changed selection before its replacement and fences late results for %o', async next => {
  await seed()
  const store = fresh()
  expect(store.reconcile('codex', a)).toBe(false)
  const finish = hold()
  const pending = store.load()
  const complete = hold()
  const changed = store.accountChanged('codex', next)
  expect(store.subscriptions.readings.codex).toBeNull()
  expect(store.subscriptions.previousAt?.codex).toBeUndefined()
  expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
  const replacement = { plan: null, meters: [shared] }
  complete({ ...sample, checked_at: updated, selections: { ...sample.selections, codex: next },
    readings: { ...sample.readings, codex: replacement } })
  await changed
  finish(sample)
  await pending
  expect(fresh().subscriptions.readings.codex).toEqual(replacement)
  const release = hold()
  const refresh = store.load(true)
  store.refuseHost('codex')
  release(sample)
  await refresh
  expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
})

it('does not persist a new selection until inventory confirms it, and removes it when inventory advances again', async () => {
  const store = await seed()
  expect(store.reconcile('codex', a)).toBe(false)
  reply({ ...sample, selections: { ...sample.selections, codex: b } })
  await store.load(true)
  expect(fresh().subscriptions.readings.codex).toBeUndefined()
  expect(store.reconcile('codex', b)).toBe(false)
  expect(fresh().subscriptions.readings.codex?.meters).toEqual([weekly])
  expect(store.reconcile('codex', { ...b, revision: 5 })).toBe(true)
  expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
})

it('cannot restore a refused reading after its previous Pinia store is disposed', async () => {
  const old = await seed()
  const finish = hold()
  const pending = old.load(true)
  old.$dispose()
  fresh().refuseHost('codex')
  finish(sample)
  await pending
  expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
})

it('does not trust malformed cache entries, dates, old formats or unrecognized keys', async () => {
  await seed()
  const saved = JSON.parse(window.localStorage.getItem(key)!)
  for (const raw of ['{', 'null', JSON.stringify({ ...saved, version: 2 })]) {
    window.localStorage.setItem(key, raw)
    expect(fresh().subscriptions).toEqual({ loading: true, failed: false, checked_at: null, readings: {} })
  }
  for (const corrupt of [
    { revision: -1 }, { account_ref: 'a' }, { checked_at: '12' }, { checked_at: '2026-02-29T00:00:00Z' },
    { meters: [null] }, { meters: [{ ...weekly, remaining_percent: '0' }] }, { meters: [{ ...weekly, remaining_percent: 101 }] },
    { meters: [{ ...weekly, resets_at: 'yesterday' }] }, { meters: [{ ...weekly, scope: ' ' }] },
  ]) {
    window.localStorage.setItem(key, JSON.stringify({ version: 1, hosts: {
      ...saved.hosts, codex: { ...saved.hosts.codex, ...corrupt }, unknown: saved.hosts.codex,
    } }))
    expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
  }
})

it('removes readings with a missing selection or invalid meter without dropping a healthy sibling', async () => {
  const store = await seed()
  for (const override of [
    { selections: { antigravity: native } },
    { readings: { ...sample.readings, codex: null }, selections: { antigravity: native } },
    { readings: { ...sample.readings, codex: { plan: null, meters: [null] } } },
    { readings: { ...sample.readings, codex: { plan: null, meters: [{ ...weekly, remaining_percent: -1 }] } } },
  ]) {
    reply({ ...sample, ...override })
    await store.load(true)
    expect(store.subscriptions.readings).toEqual({ codex: null, antigravity: sample.readings.antigravity })
    expect(fresh().subscriptions.readings).toEqual({ antigravity: sample.readings.antigravity })
  }
})

it('keeps the live UI usable without storage and drops obsolete data if a replacement write fails', async () => {
  const store = await seed()
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota exceeded') })
  store.refuseHost('codex')
  expect(fresh().subscriptions.readings.codex).toBeUndefined()
  expect(store.subscriptions.readings.antigravity).toEqual(sample.readings.antigravity)
  vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => { throw new Error('storage unavailable') })
  const cold = await seed()
  expect(cold.subscriptions).toEqual({ checked_at: measured, loading: false, failed: false, readings: sample.readings })
  cold.retire()
  expect(cold.subscriptions.readings).toEqual({})
})
