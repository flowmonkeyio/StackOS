import { reactive, shallowRef } from 'vue'
import { ApiError, apiFetch, formatApiError } from '@/lib/client'
import { createProjectRequestGate } from '@/lib/stackos/projectRequestGate'

export interface SourcePageState {
  next_cursor: number | null
  total_estimate: number | null
  loaded: boolean
  loading: boolean
  error: string | null
  denied: boolean
  readAt: Date | null
  failedNext: boolean
}

/** Paging mechanism only. Instances belong to the existing source stores. */
export function createSourcePager<T extends { id: number }>(path: (projectId: number) => string) {
  const items = shallowRef<T[]>([])
  const empty = {
    next_cursor: null, total_estimate: null, loaded: false, loading: false, error: null,
    denied: false, readAt: null, failedNext: false,
  }
  const page = reactive<SourcePageState>({ ...empty })
  let scope: { projectId: number; params: Record<string, string>; key: string } | null = null
  const requests = createProjectRequestGate()
  let pending: Promise<void> | null = null

  function reset(pluginSlug?: string) {
    if (pluginSlug && scope?.params.plugin_slug !== pluginSlug) return
    requests.invalidate()
    scope = null
    pending = null
    items.value = []
    Object.assign(page, empty)
  }

  async function read(append: boolean, active: () => boolean): Promise<void> {
    if (!scope) return
    const currentScope = scope
    const request = requests.begin(currentScope.projectId, 'page')
    let cursor = append ? page.next_cursor : null
    page.loading = true
    page.error = null
    const params = new URLSearchParams({ ...currentScope.params, limit: '50' })
    try {
      // Commit a refresh atomically at the previously reached depth. A
      // temporary failure on page two must not evict the active reader.
      const target = append ? 0 : items.value.length
      const merged = new Map((append ? items.value : []).map((item) => [item.id, item]))
      const visited = new Set<number>()
      let total: number | null
      do {
        if (cursor !== null) {
          visited.add(cursor)
          params.set('after', String(cursor))
        }
        const result = await apiFetch<{ items: T[]; next_cursor?: number | null; total_estimate?: number | null }>(`${path(currentScope.projectId)}?${params}`)
        if (!request.isCurrent() || !active()) return
        for (const item of result.items) merged.set(item.id, item)
        cursor = result.next_cursor ?? null
        if (cursor !== null && visited.has(cursor)) throw new Error('The source returned a repeated page. Refresh this source.')
        total = result.total_estimate ?? null
      } while (cursor !== null && merged.size < target)
      items.value = [...merged.values()]
      page.next_cursor = cursor
      page.total_estimate = total
      page.loaded = true
      page.readAt = new Date()
      page.denied = false
      page.failedNext = false
    } catch (err) {
      if (!request.isCurrent()) return
      if (err instanceof ApiError && [401, 403, 404, 410].includes(err.status)) {
        items.value = []
        Object.assign(page, empty, { denied: true })
      }
      page.failedNext = append && !page.denied
      page.error = formatApiError(err, 'Failed to load saved content')
    } finally {
      const current = request.isCurrent()
      request.finish()
      if (current) {
        page.loading = false
        pending = null
      }
    }
  }

  function refresh(projectId: number, params: Record<string, string> = {}, reuse = false, active = () => true): Promise<void> {
    if (!Number.isSafeInteger(projectId) || projectId <= 0) throw new TypeError('Invalid project ID')
    const key = JSON.stringify([projectId, Object.entries(params).sort()])
    if (scope?.key !== key) reset()
    else if (reuse) {
      if (pending) return pending
      if (page.loaded && !page.error) return Promise.resolve()
    }
    scope = { projectId, params: { ...params }, key }
    // Refresh retains compatible reading state until the replacement page arrives.
    pending = read(false, active)
    return pending
  }

  function loadMore(): Promise<void> {
    if (pending) return pending
    if (!scope || !page.loaded || page.next_cursor === null) return Promise.resolve()
    pending = read(true, () => true)
    return pending
  }

  return { items, page, refresh, loadMore, reset }
}
