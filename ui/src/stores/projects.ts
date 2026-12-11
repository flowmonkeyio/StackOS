// Projects store — project list and local navigation selection.

import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { ApiError, apiFetch } from '@/lib/client'
import { useAuthStore } from '@/stores/auth'
import { callOperation } from '@/lib/operations'
import { parseStackOsDate } from '@/lib/stackos/time'
import { changesOrder, type ReorderMove } from '@/components/ui/verticalReorder'
import type { SchemaWriteEnvelopeProjectCleanupResult, SchemaWriteResponseProjectOut, components } from '@/api'

export type Project = components['schemas']['ProjectOut']
export type ProjectCleanupResult = components['schemas']['ProjectCleanupResult']
export interface CreateServerProjectInput {
  name: string
  slug: string
  domain: string
  locale?: string
  niche?: string | null
}
type ProjectsPage = components['schemas']['PageResponse_ProjectOut_']
type ProjectMetadata = Pick<Project, 'id' | 'name' | 'domain' | 'is_active' | 'updated_at'>

const DEFAULT_LIMIT = 50

export function deriveProjectSlug(name: string): string {
  return name
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
}

function currentAuthorityKey(auth: ReturnType<typeof useAuthStore>): string {
  if (auth.mode !== 'server') return `mode:${auth.mode}`
  return JSON.stringify([
    auth.mode,
    auth.clientMode,
    auth.hasActiveSession,
    auth.environmentId,
    auth.userId,
    auth.csrfToken,
  ])
}

function isNewerMetadata(incoming: string, current: string): boolean {
  const nextTime = parseStackOsDate(incoming).getTime()
  const currentTime = parseStackOsDate(current).getTime()
  if (!Number.isFinite(nextTime)) return false
  if (!Number.isFinite(currentTime)) return true
  if (nextTime !== currentTime) return nextTime > currentTime
  // Project timestamps retain Python's microseconds; Date only compares milliseconds.
  const subMillisecond = (value: string) => (value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3, 6)
  return subMillisecond(incoming) > subMillisecond(current)
}

function preserveNewerMetadata(incoming: Project, current?: Project): Project {
  if (!current || !isNewerMetadata(current.updated_at, incoming.updated_at)) return incoming
  return { ...incoming, name: current.name, domain: current.domain, is_active: current.is_active, updated_at: current.updated_at }
}

export const useProjectsStore = defineStore('projects', () => {
  const items = ref<Project[]>([])
  const totalEstimate = ref<number>(0)
  const nextCursor = ref<number | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const errorStatus = ref<number | null>(null)
  const activeProjectId = ref<number | null>(null)
  const catalogLoaded = ref(false)
  const catalogComplete = ref(false)
  const managementPending = ref(false)
  // Session-local exclusion of confirmed missing IDs fences reads that began
  // before cleanup. IDs are never reused; this stores no deleted project data.
  const removedIds = ref(new Set<number>())
  const incompleteCleanups = new Map<number, Project['cleanup_json']>()
  let refreshRequest: { key: string; authorityKey: string; promise: Promise<boolean> } | null = null
  let loadedAuthorityKey: string | null = null
  let catalogGeneration = 0
  const authStore = useAuthStore()
  authStore.$subscribe(() => {
    if (loadedAuthorityKey === null) return
    const next = currentAuthorityKey(authStore)
    if (next !== loadedAuthorityKey) {
      clearCatalogue()
    }
  }, { flush: 'sync', detached: true })

  function isProjectDeleted(id: number): boolean { return removedIds.value.has(id) }

  const activeProject = computed<Project | null>(() => {
    if (activeProjectId.value === null) return null
    return items.value.find((project) => project.id === activeProjectId.value) ?? null
  })

  function _ingestPage(page: ProjectsPage, append: boolean, select = true): void {
    const rows = (append ? [...items.value, ...page.items] : page.items).filter((project) => !isProjectDeleted(project.id))
    const current = new Map(items.value.map((project) => [project.id, project]))
    items.value = [...new Map(rows.map((project) => {
      const saved = preserveNewerMetadata(project, current.get(project.id))
      const cleanup = incompleteCleanups.get(project.id)
      return [project.id, cleanup ? { ...saved, is_active: false, cleanup_json: cleanup } : saved] as const
    })).values()].sort(
      (left, right) => left.order_index - right.order_index || left.id - right.id,
    )
    nextCursor.value = page.next_cursor ?? null
    totalEstimate.value = Math.max(items.value.length, (page.total_estimate ?? items.value.length)
      - page.items.filter((project) => isProjectDeleted(project.id)).length)
    if (select && activeProjectId.value === null && !managementPending.value) {
      const firstLiveProject = items.value.find((project) => project.is_active)
      if (firstLiveProject) activeProjectId.value = firstLiveProject.id
    }
  }

  let catalogueGeneration = 0
  const catalogueLoaded = ref(false)
  function clearCatalogue(): void {
    catalogueGeneration++
    catalogGeneration++
    loadedAuthorityKey = null
    refreshRequest = null
    items.value = []
    totalEstimate.value = 0
    nextCursor.value = activeProjectId.value = null
    loading.value = false
    error.value = null
    errorStatus.value = null
    catalogueLoaded.value = false
    catalogLoaded.value = false
    catalogComplete.value = false
  }

  async function readCataloguePage(append = false): Promise<void> {
    const auth = useAuthStore()
    if (!auth.hasActiveSession || auth.clientMode !== 'desktop-catalogue' || loading.value || (append && nextCursor.value === null)) return
    const authorityKey = currentAuthorityKey(auth)
    const authorityChanged = loadedAuthorityKey !== null && loadedAuthorityKey !== authorityKey
    const identity = auth.csrfToken
    const generation = ++catalogueGeneration
    const current = () =>
      generation === catalogueGeneration &&
      auth.hasActiveSession &&
      identity === auth.csrfToken &&
      currentAuthorityKey(auth) === authorityKey
    loading.value = true
    error.value = null
    errorStatus.value = null
    // Only clear rows synchronously when the authority/scope changes; same-authority
    // refreshes retain compatible content while loading (pattern:6).
    const cursor = authorityChanged ? null : nextCursor.value
    if (authorityChanged) {
      items.value = []
      totalEstimate.value = 0
      nextCursor.value = null
      catalogueLoaded.value = false
      loadedAuthorityKey = null
    }
    try {
      const params = new URLSearchParams({ limit: String(DEFAULT_LIMIT) })
      if (append && !authorityChanged && cursor !== null) params.set('after', String(cursor))
      const page = await apiFetch<ProjectsPage>(`/api/v1/projects?${params}`)
      if (current()) {
        _ingestPage(page, append && !authorityChanged, false)
        catalogueLoaded.value = true
        loadedAuthorityKey = authorityKey
      }
    } catch (err) {
      if (generation === catalogueGeneration) {
        const status = err instanceof ApiError ? err.status : null
        const authLost =
          !auth.hasActiveSession ||
          currentAuthorityKey(auth) !== authorityKey ||
          (status !== null && [401, 403, 404].includes(status))
        if (authLost) {
          items.value = []
          totalEstimate.value = 0
          nextCursor.value = null
          loadedAuthorityKey = null
          catalogueLoaded.value = false
        }
        errorStatus.value = status
        error.value = err instanceof Error ? err.message : 'Could not load projects.'
      }
    } finally {
      if (generation === catalogueGeneration) loading.value = false
    }
  }

  function reconcileProjectMetadata(snapshots: ProjectMetadata[]): void {
    const incoming = new Map(snapshots.map((project) => [project.id, project]))
    // Portfolio rows are partial project records: update only their shared
    // metadata on already loaded IDs, never list membership/order or selection.
    items.value = items.value.map((current) => {
      const next = incoming.get(current.id)
      if (!next || !isNewerMetadata(next.updated_at, current.updated_at)) return current
      return { ...current, name: next.name, domain: next.domain,
        is_active: incompleteCleanups.has(current.id) ? false : next.is_active, updated_at: next.updated_at }
    })
  }

  async function readCatalog(activeOnly = false, allPages = false): Promise<boolean> {
    const auth = useAuthStore()
    const authorityKey = currentAuthorityKey(auth)
    const authorityChanged = loadedAuthorityKey !== null && loadedAuthorityKey !== authorityKey
    if (authorityChanged) {
      catalogGeneration++
      refreshRequest = null
      items.value = []
      totalEstimate.value = 0
      nextCursor.value = null
      activeProjectId.value = null
      catalogLoaded.value = false
      catalogComplete.value = false
      loadedAuthorityKey = null
      loading.value = false
    }

    const key = `${activeOnly}:${allPages}`
    if (refreshRequest?.key === key && refreshRequest.authorityKey === authorityKey) {
      return refreshRequest.promise
    }
    if (refreshRequest && refreshRequest.authorityKey === authorityKey) {
      await refreshRequest.promise
      return readCatalog(activeOnly, allPages)
    }
    // Creation owns its loading interval too; never overlap that write with a
    // catalog replacement that could discard its just-created row.
    if (loading.value) return false

    const readGeneration = ++catalogGeneration
    const stillCurrent = () =>
      readGeneration === catalogGeneration &&
      currentAuthorityKey(auth) === authorityKey &&
      (auth.mode !== 'server' || auth.hasActiveSession)

    const request: { key: string; authorityKey: string; promise: Promise<boolean> } = {
      key,
      authorityKey,
      promise: Promise.resolve(false),
    }
    const promise = (async () => {
      loading.value = true
      error.value = null
      catalogComplete.value = false
      try {
        const params = new URLSearchParams({ limit: String(DEFAULT_LIMIT) })
        if (activeOnly) params.set('active_only', 'true')
        let page = await apiFetch<ProjectsPage>(`/api/v1/projects?${params.toString()}`)
        if (!stillCurrent()) return false
        const rows = [...page.items]
        const seenCursors = new Set<number>()
        while (allPages && page.next_cursor != null) {
          if (seenCursors.has(page.next_cursor)) throw new Error('Project pagination did not advance. Try again.')
          seenCursors.add(page.next_cursor)
          params.set('after', String(page.next_cursor))
          page = await apiFetch<ProjectsPage>(`/api/v1/projects?${params.toString()}`)
          if (!stillCurrent()) return false
          rows.push(...page.items)
        }
        // Publish complete reads atomically; a failed later page must not
        // replace an already displayed catalog with a misleading first page.
        page = { ...page, items: rows }
        _ingestPage(page, false)
        catalogLoaded.value = true
        catalogComplete.value = !activeOnly && page.next_cursor == null
        loadedAuthorityKey = authorityKey
        return true
      } catch (err) {
        if (readGeneration === catalogGeneration) {
          if (
            (err instanceof ApiError && [401, 403].includes(err.status)) ||
            currentAuthorityKey(auth) !== authorityKey ||
            (auth.mode === 'server' && !auth.hasActiveSession)
          ) {
            items.value = []
            totalEstimate.value = 0
            nextCursor.value = null
            activeProjectId.value = null
            catalogLoaded.value = false
            catalogComplete.value = false
            loadedAuthorityKey = null
          }
          error.value = err instanceof Error ? err.message : 'failed to load projects'
        }
        return false
      } finally {
        if (refreshRequest === request) refreshRequest = null
        if (readGeneration === catalogGeneration) loading.value = false
      }
    })()
    request.promise = promise
    refreshRequest = request
    return promise
  }

  async function refresh(activeOnly = false): Promise<void> {
    if (!managementPending.value) await readCatalog(activeOnly)
  }

  async function loadAll(): Promise<boolean> {
    if (managementPending.value) return false
    return readCatalog(false, true)
  }

  async function loadMore(): Promise<void> {
    if (nextCursor.value === null || loading.value || managementPending.value) return
    const auth = useAuthStore()
    if (auth.mode === 'server' && !auth.hasActiveSession) return
    const authorityKey = currentAuthorityKey(auth)
    if (loadedAuthorityKey !== null && loadedAuthorityKey !== authorityKey) return
    const readGeneration = ++catalogGeneration
    const request = { key: `more:${nextCursor.value}`, authorityKey, promise: Promise.resolve(false) }
    request.promise = (async () => {
      loading.value = true
      error.value = null
      try {
        const params = new URLSearchParams({ limit: String(DEFAULT_LIMIT), after: String(nextCursor.value) })
        const page = await apiFetch<ProjectsPage>(`/api/v1/projects?${params.toString()}`)
        if (
          readGeneration !== catalogGeneration ||
          currentAuthorityKey(auth) !== authorityKey ||
          (auth.mode === 'server' && !auth.hasActiveSession)
        ) {
          return false
        }
        _ingestPage(page, true)
        catalogLoaded.value = true
        catalogComplete.value = page.next_cursor == null
        loadedAuthorityKey = authorityKey
        return true
      } catch (err) {
        if (readGeneration === catalogGeneration) {
          if (
            (err instanceof ApiError && [401, 403].includes(err.status)) ||
            currentAuthorityKey(auth) !== authorityKey ||
            (auth.mode === 'server' && !auth.hasActiveSession)
          ) {
            items.value = []
            totalEstimate.value = 0
            nextCursor.value = null
            activeProjectId.value = null
            catalogLoaded.value = false
            catalogComplete.value = false
            loadedAuthorityKey = null
          }
          error.value = err instanceof Error ? err.message : 'failed to load more projects'
        }
        return false
      } finally {
        if (refreshRequest === request) refreshRequest = null
        if (readGeneration === catalogGeneration) loading.value = false
      }
    })()
    refreshRequest = request
    await request.promise
  }

  async function createServerProject(input: CreateServerProjectInput): Promise<Project> {
    const auth = useAuthStore()
    if (auth.mode !== 'server') {
      throw new Error('Project creation is available only in server mode.')
    }
    if (!auth.hasActiveSession) {
      throw new Error('Sign in before creating a project.')
    }
    const name = input.name.trim()
    if (!name) throw new Error('Enter a project name.')
    if (Array.from(name).length > 200) throw new Error('Use 200 characters or fewer.')
    const slug = input.slug.trim().toLowerCase()
    if (!slug) throw new Error('Enter a project slug.')
    if (slug.length > 80 || /\s/.test(slug)) {
      throw new Error('Use a slug without spaces (80 characters or fewer).')
    }
    const domain = input.domain.trim()
    if (!domain) throw new Error('Enter a project domain.')
    if (domain.length > 255) throw new Error('Use 255 characters or fewer for the domain.')
    const locale = (input.locale ?? 'en-US').trim() || 'en-US'
    if (locale.length > 16) throw new Error('Use 16 characters or fewer for the locale.')
    const niche = input.niche?.trim() || null
    if (managementPending.value || loading.value) {
      throw new Error('Wait for the current project update.')
    }
    const authorityKey = currentAuthorityKey(auth)
    const generation = catalogGeneration
    managementPending.value = true
    try {
      const response = await callOperation<SchemaWriteResponseProjectOut>('project.create', {
        name,
        slug,
        domain,
        locale,
        ...(niche ? { niche } : {}),
      })
      const created = response.data
      if (
        generation === catalogGeneration &&
        currentAuthorityKey(auth) === authorityKey &&
        auth.hasActiveSession &&
        !isProjectDeleted(created.id)
      ) {
        const existed = items.value.some((project) => project.id === created.id)
        const next = existed
          ? items.value.map((project) => (project.id === created.id ? created : project))
          : [...items.value, created]
        items.value = next.sort(
          (left, right) => left.order_index - right.order_index || left.id - right.id,
        )
        if (!existed) {
          totalEstimate.value = Math.max(items.value.length, totalEstimate.value + 1)
        }
        catalogLoaded.value = true
        loadedAuthorityKey = authorityKey
      }
      return created
    } finally {
      managementPending.value = false
    }
  }

  async function renameProject(id: number, draft: string): Promise<Project> {
    const name = draft.trim()
    if (!name) throw new Error('Enter a project name.')
    if (Array.from(name).length > 200) throw new Error('Use 200 characters or fewer.')
    const project = getById(id)
    if (!project) throw new Error('Project is no longer available.')
    if (managementPending.value || loading.value) throw new Error('Wait for the current project update.')
    if (name === project.name) return project
    managementPending.value = true
    try {
      const response = await callOperation<SchemaWriteResponseProjectOut>('project.update', {
        project_id: id, patch: { name }, scope: 'catalog',
      })
      const saved = preserveNewerMetadata(response.data, getById(id) ?? undefined)
      items.value = items.value.map((item) => item.id === id ? saved : item)
      return saved
    } catch (err) {
      // A lost response may still have applied the name. Confirm only an
      // authoritative match; genuine failures keep the owning dialog's draft.
      const reconciled = await readCatalog(false, true)
      const current = getById(id)
      if (reconciled && current?.name === name) return current
      throw err
    } finally {
      managementPending.value = false
    }
  }

  async function deleteProject(target: Pick<Project, 'id' | 'slug'>): Promise<ProjectCleanupResult> {
    if (managementPending.value) throw new Error('Wait for the current project update.')
    const current = getById(target.id)
    if (current && current.slug !== target.slug) throw new Error('Deletion target no longer matches.')
    managementPending.value = true
    try {
      const response = await callOperation<SchemaWriteEnvelopeProjectCleanupResult>('project.delete', {
        project_id: target.id, scope: 'catalog',
        confirmation: { permanent: true, project_id: target.id, project_slug: target.slug },
      })
      const result = response?.data
      if (!result) throw new Error('Could not confirm deletion. Retry cleanup to check this project.')
      if (result.project_id !== target.id) throw new Error('Could not confirm the deletion target.')
      if (result.status === 'deleted' || result.status === 'missing') {
        removedIds.value.add(target.id)
        incompleteCleanups.delete(target.id)
        const wasLoaded = items.value.some((project) => project.id === target.id)
        items.value = items.value.filter((project) => project.id !== target.id)
        if (wasLoaded) totalEstimate.value = Math.max(items.value.length, totalEstimate.value - 1)
        // Selection/routing belongs to useProjectNavigation, including failures.
      } else if (result.status === 'incomplete') {
        const cleanup = { status: 'incomplete', operation_id: result.operation_id, error_code: result.error_code,
          ownership_required_artifact_ids: result.ownership_required_artifact_ids }
        incompleteCleanups.set(target.id, cleanup)
        items.value = items.value.map((project) => project.id === target.id ? {
          ...project, is_active: false, cleanup_json: cleanup,
        } : project)
      }
      return result
    } finally {
      managementPending.value = false
    }
  }

  async function moveProject(move: ReorderMove): Promise<boolean> {
    const live = items.value.filter((project) => project.is_active)
    if (!catalogComplete.value || loading.value || managementPending.value
      || !changesOrder(live.map((project) => String(project.id)), move)) return false
    managementPending.value = true
    let failure: string | null = null
    try {
      await callOperation<SchemaWriteResponseProjectOut>('project.move', {
        project_id: Number(move.itemKey), anchor_id: Number(move.anchorKey),
        placement: move.placement, scope: 'catalog',
      })
    } catch (err) {
      failure = err instanceof Error ? err.message : 'Could not confirm project order.'
    }
    try {
      // Stored keys for neighbors can change too. Always reconcile every page,
      // including after a rejection or an uncertain transport outcome.
      const reconciled = await readCatalog(false, true)
      if (failure) error.value = [failure, error.value].filter(Boolean).join(' ')
      return !failure && reconciled
    } finally {
      managementPending.value = false
    }
  }

  function setActiveProjectId(id: number | null): void {
    activeProjectId.value = id
  }

  function getById(id: number): Project | null {
    return items.value.find((project) => project.id === id) ?? null
  }

  return {
    items,
    clearCatalogue,
    catalogueLoaded,
    readCataloguePage,
    totalEstimate,
    nextCursor,
    loading,
    error,
    errorStatus,
    activeProjectId,
    activeProject,
    catalogLoaded,
    catalogComplete,
    managementPending,
    refresh,
    loadMore,
    loadAll,
    createServerProject,
    renameProject,
    deleteProject,
    isProjectDeleted,
    reconcileProjectMetadata,
    moveProject,
    setActiveProjectId,
    getById,
  }
})
