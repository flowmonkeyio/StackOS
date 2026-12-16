import { computed, getCurrentScope, onScopeDispose, ref } from 'vue'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { useProjectsStore } from '@/stores/projects'
import type { TrackerStatus } from '@/lib/task-tracker/types'
import type { OverviewPage, PortfolioProject } from './ticketOverview'

export interface PortfolioFilters {
  query: string
  is_active: boolean | null
  sort: 'recent' | 'name'
  ticket_status: TrackerStatus | null
}

export function useHomePortfolioInsights(allProjects = false) {
  const projects = useProjectsStore()
  const rows = ref<PortfolioProject[]>([])
  const items = computed(() => rows.value.filter((project) => !projects.isProjectDeleted(project.id)))
  const loading = ref(false)
  const error = ref<string | null>(null)
  const nextCursor = ref<number | null>(null)
  const sourceTotal = ref<number | null>(null)
  const total = computed(() => sourceTotal.value === null ? null
    : Math.max(items.value.length, sourceTotal.value - rows.value.filter((project) => projects.isProjectDeleted(project.id)).length))
  const filters = ref<PortfolioFilters>({
    query: '',
    is_active: allProjects ? null : true,
    sort: 'recent',
    ticket_status: null,
  })
  let generation = 0
  if (getCurrentScope()) onScopeDispose(() => { generation++ })

  async function load(append = false): Promise<void> {
    const request = ++generation
    loading.value = true
    error.value = null
    try {
      // Recent activity and name order have different page boundaries from
      // project order. Publish a complete join atomically for the directory.
      const next = append ? [...rows.value] : []
      const seen = new Set(next.map(row => row.id))
      let cursor = append ? nextCursor.value : null
      let total: number | null = null
      do {
        const page: OverviewPage<PortfolioProject> = await callOperation('project.portfolio', {
          ...filters.value, limit: 50, ...(cursor !== null ? { after_id: cursor } : {}),
        })
        if (request !== generation) return
        for (const item of page.items) {
          if (seen.has(item.id)) throw new Error('The project list changed. Refresh to check the order.')
          seen.add(item.id)
          next.push(item)
        }
        cursor = page.next_cursor ?? null
        if (cursor !== null && cursor !== page.items.at(-1)?.id) throw new Error('Project pagination did not advance.')
        total = page.total_estimate ?? null
      } while (allProjects && cursor !== null)
      projects.reconcileProjectMetadata(next)
      rows.value = next
      nextCursor.value = cursor
      sourceTotal.value = total
    } catch (err) {
      if (request !== generation) return
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
        rows.value = []
        nextCursor.value = null
        sourceTotal.value = null
      }
      error.value = formatApiError(err, 'Could not load project work.')
    } finally {
      if (request === generation) loading.value = false
    }
  }

  async function setFilters(next: PortfolioFilters): Promise<void> {
    filters.value = next
    rows.value = []
    nextCursor.value = null
    sourceTotal.value = null
    await load()
  }

  async function loadMore(): Promise<void> {
    if (loading.value || nextCursor.value === null) return
    await load(true)
  }

  return { items, loading, error, nextCursor, total, filters, load, loadMore, setFilters }
}
