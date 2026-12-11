import { computed, onScopeDispose, ref, type Ref } from 'vue'
import { ApiError, formatApiError } from '@/lib/client'
import type {
  ConnectedComputer,
  LocalRuntimeAuthorizeResponse,
  LocalRuntimeConnectionStatus,
  LocalRuntimeListResponse,
  LocalRuntimeReconcileResponse,
} from '@/lib/localRuntime'
import { callOperation } from '@/lib/operations'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'

export type {
  ConnectedComputer,
  LocalRuntimeAuthorizeResponse,
  LocalRuntimeConnectionStatus,
  LocalRuntimeListResponse,
  LocalRuntimeReconcileResponse,
}

export interface ConnectedComputerOption {
  value: string
  label: string
  disabled: boolean
}

export function computerStatusLabel(
  item: Pick<ConnectedComputer, 'status' | 'connection_state'>,
): string {
  if (item.status !== 'authorized') return item.status
  if (item.connection_state === 'connected') return 'Connected'
  if (item.connection_state === 'needs_attention') return 'Needs attention'
  return 'Offline'
}

export function buildComputerOptions(
  computers: readonly ConnectedComputer[],
  selectedConnectionId = '',
): ConnectedComputerOption[] {
  const list: ConnectedComputerOption[] = computers.map((item) => ({
    value: item.connection_id,
    label: `${item.connection_id} · ${computerStatusLabel(item)}`,
    disabled: item.status !== 'authorized',
  }))
  if (selectedConnectionId && !list.some((item) => item.value === selectedConnectionId)) {
    list.push({
      value: selectedConnectionId,
      label: `${selectedConnectionId} · Unavailable`,
      disabled: true,
    })
  }
  return [{ value: '', label: 'Choose a computer', disabled: false }, ...list]
}

export interface UseConnectedComputersOptions {
  projectId: Readonly<Ref<number>>
  enabled?: () => boolean
  isCurrentScope?: () => boolean
  selectedConnectionId?: Ref<string>
  fallbackError?: string
  onAuthorityLost?: (cause: unknown) => boolean
}

export function useConnectedComputers(options: UseConnectedComputersOptions) {
  const computers = ref<ConnectedComputer[]>([])
  const loading = ref(false)
  const loaded = ref(false)
  const error = ref<string | null>(null)
  const selectedConnectionId = options.selectedConnectionId ?? ref('')

  const gate = createProjectRequestGate(() => {
    computers.value = []
    loaded.value = false
    error.value = null
  })

  const computerOptions = computed(() =>
    buildComputerOptions(computers.value, selectedConnectionId.value),
  )

  function reset(): void {
    gate.invalidate()
    computers.value = []
    loading.value = false
    loaded.value = false
    error.value = null
    if (!options.selectedConnectionId) {
      selectedConnectionId.value = ''
    }
  }

  async function refresh(): Promise<void> {
    if (options.enabled && !options.enabled()) return
    if (options.isCurrentScope && !options.isCurrentScope()) return
    const projectId = options.projectId.value
    if (!Number.isSafeInteger(projectId) || projectId <= 0) return

    const token = gate.begin(projectId, 'localRuntime.list')
    const stillCurrent = () =>
      token.isCurrent() &&
      (!options.enabled || options.enabled()) &&
      (!options.isCurrentScope || options.isCurrentScope()) &&
      options.projectId.value === projectId

    loading.value = true
    error.value = null
    try {
      const result = await callOperation<LocalRuntimeListResponse>('localRuntime.list', {
        project_id: projectId,
      })
      if (!stillCurrent()) return
      const items = Array.isArray(result.items) ? result.items : []
      if (items.some((item) => item.project_id !== undefined && item.project_id !== projectId)) {
        throw new Error('Computer list scope did not match the requested project.')
      }
      computers.value = items
      loaded.value = true
    } catch (cause) {
      if (!stillCurrent()) return
      const isAuthorityLost =
        cause instanceof ApiError && [401, 403, 404].includes(cause.status)
      if (isAuthorityLost) {
        computers.value = []
        loaded.value = false
        if (!options.selectedConnectionId) {
          selectedConnectionId.value = ''
        }
      }
      if (!isAuthorityLost || !options.onAuthorityLost?.(cause)) {
        error.value = formatApiError(
          cause,
          options.fallbackError ?? 'Could not load connected computers.',
        )
      }
    } finally {
      const current = token.isCurrent()
      token.finish()
      if (current) {
        loading.value = false
      }
    }
  }

  onScopeDispose(reset)

  return {
    computers,
    loading,
    loaded,
    error,
    selectedConnectionId,
    computerOptions,
    refresh,
    reset,
  }
}

export type ConnectedComputersState = ReturnType<typeof useConnectedComputers>
