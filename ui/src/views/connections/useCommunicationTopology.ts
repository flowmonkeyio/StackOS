import { computed, onBeforeUnmount, ref, type ComputedRef } from 'vue'

import { ApiError, formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'

import type {
  CommunicationProfile,
  CommunicationRoute,
  CommunicationSurface,
  CommunicationTarget,
  MessageTone,
} from './types'

type TopologySource = 'profiles' | 'targets' | 'surfaces' | 'routes'
interface TopologyReadState {
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
}
const sources: TopologySource[] = ['profiles', 'targets', 'surfaces', 'routes']
function initialStates(): Record<TopologySource, TopologyReadState> {
  return {
    profiles: { loading: false, loaded: false, message: null },
    targets: { loading: false, loaded: false, message: null },
    surfaces: { loading: false, loaded: false, message: null },
    routes: { loading: false, loaded: false, message: null },
  }
}

export function useCommunicationTopology(projectId: ComputedRef<number>) {
  const profiles = ref<CommunicationProfile[]>([])
  const targets = ref<CommunicationTarget[]>([])
  const surfaces = ref<CommunicationSurface[]>([])
  const routes = ref<CommunicationRoute[]>([])
  const states = ref(initialStates())
  const loading = computed(() => sources.some(key => states.value[key].loading))
  const loaded = computed(() => sources.every(key => states.value[key].loaded))
  const message = computed(() => {
    const errors = sources.flatMap(key => states.value[key].message?.text ?? [])
    return errors.length ? { tone: 'danger' as const, text: errors.join('; ') } : null
  })
  let retired = false
  const receivedAt = new Map<TopologySource, string>()
  const requests = createProjectRequestGate(() => {
    receivedAt.clear()
    profiles.value = []
    targets.value = []
    surfaces.value = []
    routes.value = []
    states.value = initialStates()
  })
  onBeforeUnmount(() => { retired = true; requests.invalidate() })

  async function load(source?: TopologySource): Promise<void> {
    if (retired || !projectId.value || Number.isNaN(projectId.value)) return
    const requestedProjectId = projectId.value

    async function read<T extends { project_id: number; record_id: number }>(
      key: TopologySource, operation: string, accept: (items: T[]) => void,
    ) {
      const request = requests.begin(requestedProjectId, key, { trackPending: false })
      const isCurrent = () => request.isCurrent() && requestedProjectId === projectId.value
      states.value[key].loading = true
      try {
        const items: T[] = []
        const seen = new Set<number>()
        let cursor: number | null = null
        // Search, counts and duplicate-key checks all need the complete list.
        // A failed continuation leaves the last complete snapshot intact.
        do {
          const page: { items: T[]; next_cursor?: string | number | null } = await callOperation(operation, {
            project_id: requestedProjectId, limit: 50, ...(cursor ? { after_id: cursor } : {}),
          })
          if (!isCurrent()) return
          for (const row of page.items ?? []) {
            if (row.project_id != null && row.project_id !== requestedProjectId)
              throw new Error('A record belongs to another project. Refresh this list.')
            if (seen.has(row.record_id)) throw new Error('The list changed while loading. Refresh it to continue.')
            seen.add(row.record_id)
            items.push(row)
          }
          if (page.next_cursor == null) break
          const next = Number(page.next_cursor)
          if (!Number.isSafeInteger(next) || next <= (cursor ?? 0))
            throw new Error('The list could not be completed. Refresh it to continue.')
          cursor = next
        } while (isCurrent())
        accept(items)
        receivedAt.set(key, new Date().toISOString())
        states.value[key].loaded = true
        states.value[key].message = null
      } catch (err) {
        if (!isCurrent()) return
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
          accept([])
          receivedAt.delete(key)
          states.value[key].loaded = false
        }
        const timestamp = receivedAt.get(key)
        states.value[key].message = {
          tone: timestamp ? 'warning' : 'danger',
          text: formatApiError(err, 'Could not refresh communication setup.') +
            (timestamp ? ' Showing data from ' + formatAbsoluteDateTime(timestamp) + '.' : ''),
        }
      } finally {
        if (isCurrent()) states.value[key].loading = false
        request.finish()
      }
    }

    const reads = {
      profiles: () => read<CommunicationProfile>('profiles', 'communicationProfile.list', items => { profiles.value = items }),
      targets: () => read<CommunicationTarget>('targets', 'communicationTarget.list', items => { targets.value = items }),
      surfaces: () => read<CommunicationSurface>('surfaces', 'communicationSurface.list', items => { surfaces.value = items }),
      routes: () => read<CommunicationRoute>('routes', 'communicationRoute.list', items => { routes.value = items }),
    }
    await Promise.all((source ? [source] : sources).map(key => reads[key]()))
  }

  return { profiles, targets, surfaces, routes, states, loading, loaded, message, load }
}
