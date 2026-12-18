import { computed, getCurrentInstance, onBeforeUnmount, ref, type App, type Ref } from 'vue'

import { desktop } from '@/lib/desktop'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import type {
  DesktopDoctorResult,
  DesktopHostStatusesResult,
  DesktopMcpHostStatus,
} from '@/lib/desktop'

import { agentHostSummary } from './agentHostPresentation'

export type HostStatusState =
  | { kind: 'idle'; items: DesktopMcpHostStatus[] }
  | { kind: 'loading'; items: DesktopMcpHostStatus[] }
  | { kind: 'loaded'; items: DesktopMcpHostStatus[] }
  | { kind: 'error'; items: DesktopMcpHostStatus[]; message: string; denied?: boolean }

type PendingCatalog = { done: Promise<void>; readers: Set<Ref<HostStatusState>> }
function transport() {
  return {
    connections: new WeakMap<App, DesktopMcpHostStatus[]>(),
    models: new WeakMap<App, DesktopMcpHostStatus[]>(),
    pending: new WeakMap<App | Ref<HostStatusState>, PendingCatalog>(),
  }
}
const browser = transport()
const shell = transport()

export function useHomeAgentHostStatuses(isShell: boolean, includeModels = true) {
  const { pending, models, connections } = isShell ? shell : browser
  const retained = includeModels ? models : connections
  const app = getCurrentInstance()?.appContext.app
  let disposed = false
  const hostStatuses = ref<HostStatusState>({ kind: 'loading', items: (app && retained.get(app)) || [] })
  // Only model catalogs are shared. Home's post-repair connection refresh
  // needs a new observation, even during another read.
  const key = app && includeModels ? app : hostStatuses
  if (app) onBeforeUnmount(() => {
    disposed = true
    const current = pending.get(key)
    if (current?.readers.delete(hostStatuses) && !current.readers.size) pending.delete(key)
  })

  const hostStatusSummary = computed(() => {
    const items = hostStatuses.value.items
    if (hostStatuses.value.kind === 'loading' && !items.length) return 'Checking connections…'
    if (hostStatuses.value.kind === 'error') return 'Connection status unavailable'
    return agentHostSummary(items)
  })

  async function readStatuses() {
    return isShell
      ? desktop.hostStatuses({ includeModels })
      : callOperation<DesktopHostStatusesResult>('hostMcp.status', { include_models: includeModels })
  }

  async function loadHostStatuses(): Promise<void> {
    if (disposed) return
    hostStatuses.value = { kind: 'loading', items: hostStatuses.value.items }
    const previous = pending.get(key)
    const readers = previous?.readers ?? new Set<Ref<HostStatusState>>()
    // Another reader can join. A direct reload by an existing reader
    // supersedes the request for everyone still waiting on it.
    if (previous && !readers.has(hostStatuses)) {
      readers.add(hostStatuses)
      return previous.done
    }
    readers.add(hostStatuses)
    const current: PendingCatalog = {
      readers,
      done: readStatuses().then(result => {
        if (pending.get(key) === current) publish(result, readers)
      }, err => {
        if (pending.get(key) !== current) return
        pending.delete(key)
        const denied = err instanceof ApiError && [401, 403, 404].includes(err.status)
        if (denied && app) retained.delete(app)
        const message = formatApiError(err, 'AI tool connection status is unavailable.')
        for (const reader of readers) reader.value = {
          kind: 'error', ...(denied && { denied }), items: denied ? [] : reader.value.items, message,
        }
      }),
    }
    pending.set(key, current)
    return current.done
  }

  function applyHostStatuses(result: DesktopDoctorResult | DesktopHostStatusesResult | null): void {
    if (disposed) return
    const readers = pending.get(key)?.readers ?? new Set<Ref<HostStatusState>>()
    readers.add(hostStatuses)
    publish(result, readers)
  }

  function publish(result: DesktopDoctorResult | DesktopHostStatusesResult | null, readers: Set<Ref<HostStatusState>>) {
    pending.delete(key)
    const hosts =
      'items' in (result ?? {})
        ? (result as DesktopHostStatusesResult).items
        : (result as DesktopDoctorResult | null)?.parsed?.info?.mcp_hosts
    if (Array.isArray(hosts)) {
      if (app) retained.set(app, hosts)
      for (const reader of readers) reader.value = { kind: 'loaded', items: hosts }
      return
    }
    for (const reader of readers) reader.value = {
      kind: 'error',
      items: reader.value.items,
      message: 'AI tool connection status is unavailable.',
    }
  }

  return {
    hostStatuses,
    hostStatusSummary,
    loadHostStatuses,
    applyHostStatuses,
  }
}
