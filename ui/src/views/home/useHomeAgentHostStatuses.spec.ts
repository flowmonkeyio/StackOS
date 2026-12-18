import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { desktop, type DesktopMcpHostStatus } from '@/lib/desktop'
import { useHomeAgentHostStatuses } from './useHomeAgentHostStatuses'
import { defineComponent, h, onMounted, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('@/lib/operations', () => ({ callOperation: vi.fn() }))
vi.mock('@/lib/desktop', () => ({ desktop: { hostStatuses: vi.fn() } }))
beforeEach(() => {
  vi.mocked(callOperation).mockReset()
  vi.mocked(desktop.hostStatuses).mockReset()
})

const catalogHost: DesktopMcpHostStatus = {
  host_key: 'codex',
  status: 'registered_current',
  connection_state: 'connected',
  agent_execution: {
    sandboxes: ['workspace-write', 'read-only'],
    review_sandbox: 'workspace-write',
    models: ['fixture-model'],
    custom_models: false,
    provider_selection: true,
    profile_selection: false,
    requires_provider_model: false,
    notes: 'Fixture catalog; access is not checked.',
    sources: ['https://example.com/catalog'],
    checked_on: '2026-11-05',
    credential_status: 'not_checked',
    model_access: 'not_checked',
  },
}

function mountReaders(...options: Parameters<typeof useHomeAgentHostStatuses>[]) {
  const readers: ReturnType<typeof useHomeAgentHostStatuses>[] = []
  const generation = ref(0)
  const components = options.map((args, index) => ({ setup() {
    readers[index] = useHomeAgentHostStatuses(...args)
    return () => null
  } }))
  const wrapper = mount({ setup: () => () => components.map((reader, index) => h(reader, { key: `${generation.value}:${index}` })) })
  return { wrapper, readers, remount: async () => { readers.length = 0; generation.value++; await flushPromises() } }
}

describe('home host status transport', () => {
  it('shares simultaneous editor and role catalog reads by app and transport, then refreshes', async () => {
    vi.mocked(callOperation).mockResolvedValue({ items: [{ ...catalogHost, message: 'REST' }] })
    vi.mocked(desktop.hostStatuses).mockResolvedValue({ ok: true, items: [{ ...catalogHost, message: 'IPC' }] })
    const { wrapper, readers, remount } = mountReaders([false], [false], [true], [true], [false, false])
    const other = mountReaders([false])
    try {
      await Promise.all([...readers, ...other.readers].map(reader => reader.loadHostStatuses()))
      expect(callOperation).toHaveBeenCalledTimes(3)
      expect(callOperation).toHaveBeenNthCalledWith(1, 'hostMcp.status', { include_models: true })
      expect(callOperation).toHaveBeenNthCalledWith(2, 'hostMcp.status', { include_models: false })
      expect(callOperation).toHaveBeenNthCalledWith(3, 'hostMcp.status', { include_models: true })
      expect(desktop.hostStatuses).toHaveBeenCalledTimes(1)
      expect(readers.map(reader => reader.hostStatuses.value.items[0]?.message))
        .toEqual(['REST', 'REST', 'IPC', 'IPC', 'REST'])
      expect(readers.every(reader => reader.hostStatuses.value.kind === 'loaded')).toBe(true)
      await readers[1]!.loadHostStatuses()
      expect(callOperation).toHaveBeenCalledTimes(4)
      await remount()
      expect(readers.map(reader => reader.hostStatuses.value.items[0]?.message))
        .toEqual(['REST', 'REST', 'IPC', 'IPC', 'REST'])
    } finally { wrapper.unmount(); other.wrapper.unmount() }
  })

  it('clears both readers on shared denial and allows a fresh retry', async () => {
    const { wrapper, readers } = mountReaders([false], [false])
    try {
      for (const reader of readers) reader.applyHostStatuses({ ok: true, items: [catalogHost] })
      vi.mocked(callOperation).mockRejectedValueOnce(new ApiError('Access denied', 403, null))
        .mockResolvedValue({ items: [catalogHost] })
      await Promise.all(readers.map(reader => reader.loadHostStatuses()))
      expect(callOperation).toHaveBeenCalledTimes(1)
      for (const reader of readers) expect(reader.hostStatuses.value).toMatchObject({ kind: 'error', denied: true, items: [] })
      await Promise.all(readers.map(reader => reader.loadHostStatuses()))
      expect(callOperation).toHaveBeenCalledTimes(2)
      for (const reader of readers) expect(reader.hostStatuses.value).toEqual({ kind: 'loaded', items: [catalogHost] })
    } finally { wrapper.unmount() }
  })

  it('retires the shared catalog for both readers on a newer doctor snapshot and reload', async () => {
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ items: [{ ...catalogHost, message: 'Fresh catalog' }] })
    const { wrapper, readers, remount } = mountReaders([false], [false])
    try {
      const state = readers[0]!
      const pending = readers.map(reader => reader.loadHostStatuses())
      expect(callOperation).toHaveBeenCalledTimes(1)
      state.applyHostStatuses({ ok: true, items: [{ ...catalogHost, message: 'Current doctor capability' }] })
      for (const reader of readers) expect(reader.hostStatuses.value.items[0]?.message).toBe('Current doctor capability')
      const fresh = state.loadHostStatuses()
      expect(callOperation).toHaveBeenCalledTimes(2)
      expect(state.hostStatuses.value.items[0]?.message).toBe('Current doctor capability')
      await fresh
      finish({ items: [{ ...catalogHost, message: 'Older refresh capability' }] })
      await Promise.all(pending)
      expect(state.hostStatuses.value.items[0]?.message).toBe('Fresh catalog')
      expect(readers[1]!.hostStatuses.value.items[0]?.message).toBe('Current doctor capability')
      await remount()
      for (const reader of readers) expect(reader.hostStatuses.value.items[0]?.message).toBe('Fresh catalog')
    } finally { wrapper.unmount() }
  })

  it('lets a direct reload replace both readers’ pending catalog and ignores a late denial', async () => {
    let reject!: (cause: Error) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail }))
      .mockResolvedValueOnce({ items: [catalogHost] })
    const { wrapper, readers, remount } = mountReaders([false], [false])
    try {
      const pending = readers.map(reader => reader.loadHostStatuses())
      const fresh = readers[1]!.loadHostStatuses()
      expect(callOperation).toHaveBeenCalledTimes(2)
      await fresh
      reject(new ApiError('Retired access denial', 403, null))
      await Promise.all(pending)
      for (const reader of readers) expect(reader.hostStatuses.value).toEqual({ kind: 'loaded', items: [catalogHost] })
      await remount()
      for (const reader of readers) expect(reader.hostStatuses.value.items).toEqual([catalogHost])
    } finally { wrapper.unmount() }
  })
  it('keeps a current doctor snapshot when an older refresh completes', async () => {
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const state = useHomeAgentHostStatuses(false)
    const pending = state.loadHostStatuses()
    state.applyHostStatuses({ ok: true, items: [{ ...catalogHost, message: 'Current doctor capability' }] })
    finish({ items: [{ ...catalogHost, message: 'Older refresh capability' }] })
    await pending
    expect(state.hostStatuses.value.items[0]?.message).toBe('Current doctor capability')
  })
  it('keeps the latest refresh when older success or failure finishes late', async () => {
    let finish!: (value: unknown) => void
    let fail!: (error: Error) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise((resolve, reject) => { finish = resolve; fail = reject }))
      .mockResolvedValue({ items: [{ ...catalogHost, message: 'Current native capability' }] })
    const state = useHomeAgentHostStatuses(false)
    const old = state.loadHostStatuses()
    await state.loadHostStatuses()
    finish({ items: [{ ...catalogHost, message: 'Old account capability' }] })
    await old
    expect(state.hostStatuses.value.items[0]?.message).toBe('Current native capability')
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject }))
      .mockResolvedValue({ items: [{ ...catalogHost, message: 'New current capability' }] })
    const older = state.loadHostStatuses()
    await state.loadHostStatuses()
    fail(new Error('Retired refresh failed')); await older
    expect(state.hostStatuses.value.kind).toBe('loaded')
    expect(state.hostStatuses.value.items[0]?.message).toBe('New current capability')
  })
  it('never replaces retained current connections with a retired reader result', async () => {
    const visible = ref(true)
    let state!: ReturnType<typeof useHomeAgentHostStatuses>
    let finish!: (value: unknown) => void
    vi.mocked(callOperation).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValue({ ok: true, items: [{ ...catalogHost, message: 'Current connection' }] })
    const Reader = defineComponent({ setup() { state = useHomeAgentHostStatuses(false); onMounted(state.loadHostStatuses); return () => null } })
    const wrapper = mount(defineComponent({ setup: () => () => visible.value ? h(Reader) : null }))
    try {
      visible.value = false; await flushPromises()
      visible.value = true; await flushPromises()
      finish({ ok: true, items: [{ ...catalogHost, message: 'Retired connection' }] }); await flushPromises()
      visible.value = false; await flushPromises()
      vi.mocked(callOperation).mockImplementation(() => new Promise(() => {}))
      visible.value = true; await flushPromises()
      expect(state.hostStatuses.value.items[0]?.message).toBe('Current connection')
      expect(state.hostStatusSummary.value).not.toContain('Refreshing')
    } finally { wrapper.unmount() }
  })
  it('uses real browser operation data and retains last checked rows when refresh fails', async () => {
    const hosts = [catalogHost]
    vi.mocked(callOperation).mockResolvedValue({ ok: true, items: hosts })
    const state = useHomeAgentHostStatuses(false)
    await state.loadHostStatuses()
    expect(callOperation).toHaveBeenCalledWith('hostMcp.status', { include_models: true })
    expect(desktop.hostStatuses).not.toHaveBeenCalled()
    expect(state.hostStatuses.value).toEqual({ kind: 'loaded', items: hosts })
    vi.mocked(callOperation).mockRejectedValue(new Error('Service unavailable'))
    await state.loadHostStatuses()
    expect(state.hostStatuses.value).toEqual({
      kind: 'error',
      items: hosts,
      message: 'Service unavailable',
    })
  })

  it('keeps connection-only and model-picker snapshots separate within one app', async () => {
    const includeModels = ref(false)
    let state!: ReturnType<typeof useHomeAgentHostStatuses>
    let finishModels!: (value: unknown) => void
    vi.mocked(callOperation)
      .mockResolvedValueOnce({ items: [{ ...catalogHost, message: 'Connection only' }] })
      .mockImplementationOnce(() => new Promise(resolve => { finishModels = resolve }))
      .mockImplementation(() => new Promise(() => {}))
    const Reader = defineComponent({ setup() {
      state = useHomeAgentHostStatuses(false, includeModels.value)
      onMounted(state.loadHostStatuses)
      return () => null
    } })
    const wrapper = mount(defineComponent({ setup: () => () => h(Reader, { key: String(includeModels.value) }) }))
    try {
      await flushPromises()
      expect(callOperation).toHaveBeenLastCalledWith('hostMcp.status', { include_models: false })
      includeModels.value = true; await flushPromises()
      expect(state.hostStatuses.value.items).toEqual([])
      expect(callOperation).toHaveBeenLastCalledWith('hostMcp.status', { include_models: true })
      finishModels({ items: [{ ...catalogHost, message: 'Native models' }] }); await flushPromises()
      expect(state.hostStatuses.value.items[0]?.message).toBe('Native models')
      includeModels.value = false; await flushPromises()
      expect(state.hostStatuses.value.items[0]?.message).toBe('Connection only')
    } finally { wrapper.unmount() }
  })

  it.each([catalogHost, { host_key: 'codex' }])(
    'preserves native IPC rows with or without a catalog, without duplicate browser reads',
    async (host) => {
      vi.mocked(desktop.hostStatuses).mockResolvedValue({ ok: true, items: [host] })
      const state = useHomeAgentHostStatuses(true)
      await state.loadHostStatuses()
      expect(state.hostStatuses.value).toEqual({ kind: 'loaded', items: [host] })
      expect(desktop.hostStatuses).toHaveBeenCalledTimes(1)
      expect(desktop.hostStatuses).toHaveBeenCalledWith({ includeModels: true })
      expect(callOperation).not.toHaveBeenCalled()
    },
  )
})
