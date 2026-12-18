import { computed, getCurrentInstance, onBeforeUnmount, onMounted, provide, ref, type App } from 'vue'
import type { SchemaActiveTaskOut, SchemaActiveTasksOut } from '@/api'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { markUsageSnapshot, subscribeUsageUpdates, usageSnapshotCheckpoint, usageSnapshotMatches, type UsageFeedState } from '@/lib/usageUpdates'
import { createUsageReadOwner } from '@/lib/usageReads'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { useProjectsStore } from '@/stores/projects'

// Retain only the last global and project Home per app. No transport or
// freshness survives navigation; every mount revalidates its exact scope.
type Snapshot = { projectId: number | null; rows: SchemaActiveTaskOut[]; asOf: string }
type Reader = { projectId: number | null; revoke: (message: string) => void }
type TaskViews = { snapshots: Map<'global' | 'project', Snapshot>; readers: Set<Reader> }
const retained = new WeakMap<App, TaskViews>()

/** One mounted Home scope, one shared transport, paged bulk reads only. */
export function useActiveTasks(projectId: number | null) {
  const projects = useProjectsStore()
  const app = getCurrentInstance()!.appContext.app
  const views: TaskViews = retained.get(app) ?? { snapshots: new Map(), readers: new Set() }
  retained.set(app, views)
  const { snapshots, readers } = views
  const slot = projectId === null ? 'global' : 'project'
  const previous = snapshots.get(slot)
  const cached = previous?.projectId === projectId ? previous : null
  const rows = ref<SchemaActiveTaskOut[]>(cached?.rows ?? [])
  const loading = ref(true)
  const error = ref<string | null>(null)
  const asOf = ref<string | null>(cached?.asOf ?? null)
  const transport = ref<UsageFeedState>({ status: 'connecting', receivedAt: null })
  const snapshotCurrent = ref(false)
  const feed = computed<UsageFeedState>(() => ({
    ...transport.value,
    status: snapshotCurrent.value && !error.value ? transport.value.status
      : transport.value.status === 'live' ? 'reconnecting' : transport.value.status,
  }))
  provide(usageFeedKey, feed)
  const items = computed(() => rows.value.flatMap((row) => {
    if (projects.isProjectDeleted(row.project_id)) return []
    const current = projects.getById(row.project_id)
    if (current?.cleanup_json || (projectId === null && current?.is_active === false)) return []
    return [{ ...row, project: current ?? row.project }]
  }))
  let retired = false
  let version = 0
  let reads = createUsageReadOwner()
  let unsubscribe: (() => void) | null = null
  let acceptedSnapshot: { checkpoint: ReturnType<typeof usageSnapshotCheckpoint>; token?: string | null } | null = null

  // Home and a header tool can display the same scope at once. Refusal retires
  // both views and fences reads already in flight, including later pages.
  const reader: Reader = { projectId, revoke(message) {
    version++
    reads.stop()
    reads = createUsageReadOwner()
    loading.value = false
    acceptedSnapshot = null
    snapshotCurrent.value = false
    rows.value = []
    asOf.value = null
    error.value = message
  } }
  function reportFailure(cause: unknown, fallback: string) {
    const message = formatApiError(cause, fallback)
    if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
      if (snapshots.get(slot)?.projectId === projectId) snapshots.delete(slot)
      for (const view of readers) if (view.projectId === projectId) view.revoke(message)
    } else {
      error.value = message
      snapshotCurrent.value = false
    }
  }

  async function drain(current: () => boolean): Promise<void> {
    if (retired) return
    const request = version
    const checkpoint = usageSnapshotCheckpoint(projectId)
    try {
      const next: SchemaActiveTaskOut[] = []
      let cursor: number | null = null
      let readToken: string | null | undefined
      let page: SchemaActiveTasksOut
      do {
        page = await callOperation<SchemaActiveTasksOut>(
          projectId === null ? 'tracker.activeTasksAll' : 'tracker.activeTasks', {
            ...(projectId === null ? {} : { project_id: projectId }),
            limit: 200, ...(cursor === null ? {} : { after_id: cursor }),
          },
        )
        if (retired || request !== version) return
        // A newer read is already queued. Only finish obsolete pages if
        // they can still supply the first complete list.
        if (!current() && asOf.value !== null) return
        if (cursor === null) readToken = page.read_token
        else if (readToken !== page.read_token) readToken = null
        if (page.scope !== (projectId === null ? 'global' : 'project') || page.project_id !== projectId
          || page.items.some(row => projectId !== null && row.project_id !== projectId))
          throw new Error('Active task response scope did not match the requested Home.')
        next.push(...page.items)
        const after = page.next_cursor ?? null
        if (after !== null && (after <= (cursor ?? 0) || !page.items.length))
          throw new Error('Active task pagination did not advance.')
        cursor = after
      } while (cursor !== null)
      if (current() && !usageSnapshotMatches(projectId, checkpoint, readToken)) void schedule(true)
      const accepted = current()
      // A first complete scoped response is useful even when the stream
      // crossed it. Display it without granting freshness or retaining it
      // for return; the ordered trailing read still owns acceptance.
      if (!accepted && asOf.value !== null) return
      projects.reconcileProjectMetadata(next.map(row => row.project))
      rows.value = next
      asOf.value = page!.as_of
      error.value = null
      snapshotCurrent.value = accepted && markUsageSnapshot(projectId, checkpoint, readToken)
      if (accepted) {
        acceptedSnapshot = { checkpoint, token: readToken }
        snapshots.set(slot, { projectId, rows: next, asOf: page!.as_of })
      }
    } catch (cause) {
      if (retired || request !== version) return
      reportFailure(cause, 'Could not refresh active tasks.')
    }
  }

  function schedule(invalidate: boolean): Promise<void> {
    if (retired) return Promise.resolve()
    return reads.read(String(projectId), drain, { invalidate })
  }

  // Only mount and operator actions request feedback. A manual refresh can
  // join an in-flight stream read, including its ordered replacement.
  async function refresh(): Promise<void> {
    if (retired) return
    const request = version
    loading.value = true
    try { await schedule(false) }
    finally { if (!retired && request === version) loading.value = false }
  }

  onMounted(() => {
    readers.add(reader)
    unsubscribe = subscribeUsageUpdates(projectId, {
      coalesceStatusWithUsage: true,
      usage: (_updates, initial) => {
        if (initial && acceptedSnapshot && !error.value && markUsageSnapshot(projectId, acceptedSnapshot.checkpoint, acceptedSnapshot.token)) snapshotCurrent.value = true
        else void schedule(!initial)
      },
      status: () => { void schedule(true) },
      resume: () => { void schedule(true) },
      connection: state => {
        transport.value = state
        if (state.status !== 'live') snapshotCurrent.value = false
      },
      error: cause => reportFailure(cause, 'Active task updates are reconnecting.'),
    })
    void refresh()
  })
  onBeforeUnmount(() => {
    readers.delete(reader)
    retired = true
    reads.stop()
    version += 1
    unsubscribe?.()
  })
  return { items, loading, error, asOf, feed, refresh }
}
