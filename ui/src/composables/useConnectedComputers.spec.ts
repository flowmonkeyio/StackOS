import { mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/client'
import type { ConnectedComputer } from '@/lib/localRuntime'
import {
  buildComputerOptions,
  computerStatusLabel,
  useConnectedComputers,
} from './useConnectedComputers'

const callOperation = vi.hoisted(() => vi.fn())
vi.mock('@/lib/operations', () => ({ callOperation }))

const CONN_A = '11111111-1111-4111-8111-111111111111'
const CONN_B = '22222222-2222-4222-8222-222222222222'

function makeComputer(overrides: Partial<ConnectedComputer> = {}): ConnectedComputer {
  return {
    project_id: 7,
    connection_id: CONN_A,
    status: 'authorized',
    connection_state: 'connected',
    unresolved_tasks: [],
    ...overrides,
  }
}

afterEach(() => {
  callOperation.mockReset()
  vi.restoreAllMocks()
})

describe('useConnectedComputers', () => {
  it('formats computer status labels and option lists without selecting a default', () => {
    expect(computerStatusLabel({ status: 'authorized', connection_state: 'connected' })).toBe('Connected')
    expect(computerStatusLabel({ status: 'authorized', connection_state: 'needs_attention' })).toBe('Needs attention')
    expect(computerStatusLabel({ status: 'authorized', connection_state: 'disconnected' })).toBe('Offline')
    expect(computerStatusLabel({ status: 'revoked', connection_state: 'disconnected' })).toBe('revoked')

    const options = buildComputerOptions(
      [
        makeComputer({ connection_id: CONN_A, status: 'authorized', connection_state: 'connected' }),
        makeComputer({ connection_id: CONN_B, status: 'revoked', connection_state: 'disconnected' }),
      ],
      '33333333-3333-4333-8333-333333333333',
    )
    expect(options).toEqual([
      { value: '', label: 'Choose a computer', disabled: false },
      { value: CONN_A, label: `${CONN_A} · Connected`, disabled: false },
      { value: CONN_B, label: `${CONN_B} · revoked`, disabled: true },
      {
        value: '33333333-3333-4333-8333-333333333333',
        label: '33333333-3333-4333-8333-333333333333 · Unavailable',
        disabled: true,
      },
    ])
  })

  it('retains existing computers on same-project refresh, fences late/cross-project responses, and clears on 401/403/404', async () => {
    const projectId = ref(7)
    const onAuthorityLost = vi.fn(() => false)
    let state!: ReturnType<typeof useConnectedComputers>
    const wrapper = mount(
      defineComponent({
        setup() {
          state = useConnectedComputers({
            projectId,
            onAuthorityLost,
          })
          return () => null
        },
      }),
    )

    const initial = makeComputer()
    callOperation.mockResolvedValueOnce({ items: [initial] })
    await state.refresh()
    expect(state.computers.value).toEqual([initial])
    expect(state.loaded.value).toBe(true)

    // Same-project refresh keeps existing items mounted while loading (pattern:6).
    let resolveRefresh!: (value: unknown) => void
    callOperation.mockImplementationOnce(() => new Promise((done) => { resolveRefresh = done }))
    const refreshing = state.refresh()
    expect(state.loading.value).toBe(true)
    expect(state.computers.value).toEqual([initial])
    resolveRefresh({ items: [makeComputer({ connection_state: 'disconnected' })] })
    await refreshing
    expect(state.loading.value).toBe(false)
    expect(state.computers.value[0]?.connection_state).toBe('disconnected')

    // Late response after switching projects is discarded.
    let resolveLate!: (value: unknown) => void
    callOperation.mockImplementationOnce(() => new Promise((done) => { resolveLate = done }))
    const stale = state.refresh()
    projectId.value = 8
    callOperation.mockResolvedValueOnce({ items: [makeComputer({ project_id: 8, connection_id: CONN_B })] })
    await state.refresh()
    resolveLate({ items: [makeComputer({ project_id: 7, connection_id: CONN_A })] })
    await stale
    expect(state.computers.value.map((item) => item.connection_id)).toEqual([CONN_B])

    // Cross-project response payload is rejected.
    callOperation.mockResolvedValueOnce({ items: [makeComputer({ project_id: 99, connection_id: CONN_A })] })
    await state.refresh()
    expect(state.error.value).toContain('did not match')
    expect(onAuthorityLost).not.toHaveBeenCalled()

    // 403 clears computers and selectedConnectionId.
    state.selectedConnectionId.value = CONN_B
    callOperation.mockRejectedValueOnce(new ApiError('Forbidden', 403, null))
    await state.refresh()
    expect(onAuthorityLost).toHaveBeenCalledTimes(1)
    expect(state.computers.value).toEqual([])
    expect(state.loaded.value).toBe(false)
    expect(state.selectedConnectionId.value).toBe('')
    expect(state.error.value).toContain('Forbidden')

    // When onAuthorityLost handles the denial, local error stays null.
    onAuthorityLost.mockReturnValueOnce(true)
    callOperation.mockRejectedValueOnce(new ApiError('Unauthorized', 401, null))
    await state.refresh()
    expect(onAuthorityLost).toHaveBeenCalledTimes(2)
    expect(state.error.value).toBeNull()

    wrapper.unmount()
  })

  it('clears loading immediately when a superseding same-project refresh settles before an earlier request', async () => {
    const projectId = ref(7)
    let state!: ReturnType<typeof useConnectedComputers>
    const wrapper = mount(
      defineComponent({
        setup() {
          state = useConnectedComputers({ projectId })
          return () => null
        },
      }),
    )

    // Reversed completion order: refresh #2 supersedes #1 and settles first.
    let resolveFirst!: (value: unknown) => void
    let resolveSecond!: (value: unknown) => void
    callOperation
      .mockImplementationOnce(() => new Promise((done) => { resolveFirst = done }))
      .mockImplementationOnce(() => new Promise((done) => { resolveSecond = done }))

    const first = state.refresh()
    expect(state.loading.value).toBe(true)
    const second = state.refresh()
    expect(state.loading.value).toBe(true)

    const secondItem = makeComputer({ connection_id: CONN_B, connection_state: 'connected' })
    resolveSecond({ items: [secondItem] })
    await second
    expect(state.loading.value).toBe(false)
    expect(state.loaded.value).toBe(true)
    expect(state.computers.value).toEqual([secondItem])

    // Settling the superseded first request must be ignored and keep loading false.
    resolveFirst({ items: [makeComputer({ connection_id: CONN_A, connection_state: 'disconnected' })] })
    await first
    expect(state.loading.value).toBe(false)
    expect(state.computers.value).toEqual([secondItem])

    // Normal completion order: superseded #3 settling early must not clear #4's loading state.
    let resolveThird!: (value: unknown) => void
    let resolveFourth!: (value: unknown) => void
    callOperation
      .mockImplementationOnce(() => new Promise((done) => { resolveThird = done }))
      .mockImplementationOnce(() => new Promise((done) => { resolveFourth = done }))

    const third = state.refresh()
    const fourth = state.refresh()
    resolveThird({ items: [makeComputer({ connection_id: CONN_A })] })
    await third
    expect(state.loading.value).toBe(true)
    expect(state.computers.value).toEqual([secondItem])

    const fourthItem = makeComputer({ connection_id: CONN_A, connection_state: 'needs_attention' })
    resolveFourth({ items: [fourthItem] })
    await fourth
    expect(state.loading.value).toBe(false)
    expect(state.computers.value).toEqual([fourthItem])

    wrapper.unmount()
  })
})
