import { computed, ref, type Ref } from 'vue'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { patchUsageAfter, patchUsageSnapshot, usageCheckpoint, type UsageProjection } from '@/lib/usageUpdates'
import { currentFocusedDetail } from './detailUtils'
import { mergeFocusedTrackerSnapshot } from './viewModel'
import type { TrackerGraphTicketSelection } from './viewTypes'

type PendingDetailMetrics = {
  taskKey: string
  tasks: Map<string, { rev: number; item: TrackerTask }>
  tickets: Map<string, { rev: number; item: TrackerTicket }>
}

export interface ResetDetailOptions {
  clearRetained?: boolean
  error?: string | null
  clearPendingMetrics?: boolean
}

export interface UseTrackerViewDetailOptions {
  projectId: Readonly<Ref<number>>
  viewProjectId: number
  isReadOnly: Readonly<Ref<boolean>>
  isCatalogue: Readonly<Ref<boolean>>
  isServerMode: Readonly<Ref<boolean>>
  detailTaskKey: Readonly<Ref<string>>
  detailTicketKey: Readonly<Ref<string>>
  snapshot: Ref<TrackerSnapshot | null>
  graphSnapshot: () => TrackerSnapshot | null
  graphInspectorVisible: () => boolean
  graphSelectedTicket: () => TrackerGraphTicketSelection | null
  currentScope: () => boolean
  currentDetailTaskKey: () => string
  loadMetricsOnly: () => Promise<boolean>
  onContentRefreshed: () => void
  onSyncTask: (task: TrackerTask | null) => void
  onSwitchTask: () => void
  onTaskLoaded: (task: TrackerTask) => void
  onDetailRefused: () => void
}

export function useTrackerViewDetail(options: UseTrackerViewDetailOptions) {
  const detailSnapshot = ref<TrackerSnapshot | null>(null)
  let retainedDetail: TrackerSnapshot | null = null
  const detailLoading = ref(false)
  const detailError = ref<string | null>(null)
  let detailSequence = 0
  let detailRead: { taskKey: string; promise: Promise<void> } | null = null
  const pendingDetailMetrics = new Set<PendingDetailMetrics>()

  const detailTask = computed(() =>
    detailSnapshot.value?.tasks.find((task) => task.key === options.detailTaskKey.value) ?? null,
  )
  const detailTickets = computed(() =>
    detailSnapshot.value?.tickets.filter((ticket) => ticket.task_key === options.detailTaskKey.value) ?? [],
  )
  const detailTicket = computed(() =>
    detailTickets.value.find((ticket) => ticket.key === options.detailTicketKey.value) ?? null,
  )

  function clearRetainedDetail(): void {
    retainedDetail = null
  }

  function patchDetailUsage(next: UsageProjection): void {
    patchUsageSnapshot(detailSnapshot.value, next)
  }

  function patchDetailMetrics(next: TrackerSnapshot): void {
    if (options.isCatalogue.value) return
    const demand = next.metric_demand
    if (next.projection === 'ui' && !demand) return
    const updates = {
      tasks: next.tasks.filter((task) => !demand || demand.task_keys.includes(task.key)),
      tickets: next.tickets.filter((ticket) => !demand || demand.ticket_keys.includes(ticket.key)),
    }
    patchUsageSnapshot(detailSnapshot.value, updates)
    patchUsageSnapshot(retainedDetail, updates)
    for (const pending of pendingDetailMetrics) {
      for (const item of updates.tasks) {
        if (item.key === pending.taskKey) pending.tasks.set(item.key, { rev: next.tracker.rev, item })
      }
      for (const item of updates.tickets) {
        if (item.task_key === pending.taskKey) pending.tickets.set(item.key, { rev: next.tracker.rev, item })
      }
    }
  }

  async function withCurrentDetailMetrics(
    taskKey: string,
    read: () => Promise<TrackerSnapshot>,
  ): Promise<TrackerSnapshot> {
    // Lightweight stream frames invalidate demand without carrying metrics.
    // Retain only patches accepted while this primary read is pending, so its
    // full content cannot roll current usage (including explicit nulls) backward.
    const pending: PendingDetailMetrics = { taskKey, tasks: new Map(), tickets: new Map() }
    pendingDetailMetrics.add(pending)
    try {
      const next = await read()
      patchUsageSnapshot(next, {
        tasks: [...pending.tasks.values()].filter((update) => update.rev >= next.tracker.rev).map((update) => update.item),
        tickets: [...pending.tickets.values()].filter((update) => update.rev >= next.tracker.rev).map((update) => update.item),
      })
      return next
    } finally {
      pendingDetailMetrics.delete(pending)
    }
  }

  async function loadDetail(taskKey: string, minRevision?: number): Promise<void> {
    if (options.isCatalogue.value) return readDetail(taskKey)
    if (minRevision === undefined && detailRead?.taskKey === taskKey) return detailRead.promise
    const covered = () => detailSnapshot.value?.tasks[0]?.key === taskKey && detailSnapshot.value.tracker.rev >= minRevision!
    if (minRevision !== undefined) {
      if (covered()) return
      while (detailRead?.taskKey === taskKey) {
        await detailRead.promise
        if (!options.currentScope() || options.currentDetailTaskKey() !== taskKey || covered()) return
      }
    }
    const read = { taskKey, promise: readDetail(taskKey, minRevision) }
    detailRead = read
    try {
      await read.promise
    } finally {
      if (detailRead === read) detailRead = null
    }
  }

  async function readDetail(taskKey: string, minRevision?: number): Promise<void> {
    if (!options.currentScope() || options.currentDetailTaskKey() !== taskKey) return
    const sequence = ++detailSequence
    const usageVersion = options.isCatalogue.value ? 0 : usageCheckpoint()
    detailLoading.value = true
    detailError.value = null
    if (detailSnapshot.value?.tasks[0]?.key !== taskKey) {
      detailSnapshot.value = null
      options.onSwitchTask()
    }
    try {
      if (options.isReadOnly.value) {
        const next = await callOperation<TrackerSnapshot>('tracker.get', {
          project_id: options.projectId.value, task_key: taskKey, task_index_only: false,
          projection: 'ui', include_graph: false, metric_demand: { task_keys: [], ticket_keys: [] },
        })
        if (!options.currentScope() || sequence !== detailSequence || options.currentDetailTaskKey() !== taskKey) return
        const task = next.tasks[0]
        if (next.projection !== 'ui' || next.tracker.project_id !== options.projectId.value
          || next.tasks.length !== 1 || !task || task.project_id !== options.projectId.value || task.key !== taskKey
          || next.tickets.some((ticket) => ticket.project_id !== options.projectId.value || ticket.task_id !== task.id || ticket.task_key !== taskKey)) {
          detailSnapshot.value = null
          throw new Error('The selected task is unavailable. Use Refresh to retry.')
        }
        detailSnapshot.value = next
        return
      }
      if (options.isCatalogue.value) {
        const next = await callOperation<TrackerSnapshot>('tracker.get', {
          project_id: options.projectId.value, task_key: taskKey,
          projection: 'full', task_index_only: false, include_graph: false,
        })
        if (!options.currentScope() || sequence !== detailSequence || options.currentDetailTaskKey() !== taskKey) return
        const task = next.tasks[0]
        if (next.projection === 'ui' || next.tracker.project_id !== options.projectId.value
          || next.tasks.length !== 1 || !task || task.project_id !== options.projectId.value || task.key !== taskKey
          || !('context_json' in task)
          || next.tickets.some((ticket) => ticket.project_id !== options.projectId.value || ticket.task_id !== task.id || ticket.task_key !== taskKey || !('context_json' in ticket))) {
          detailSnapshot.value = null
          throw new Error('The selected task is unavailable. Use Refresh to retry.')
        }
        detailSnapshot.value = next
        if (options.snapshot.value) options.snapshot.value = mergeFocusedTrackerSnapshot(options.snapshot.value, next)
        if (options.detailTaskKey.value === taskKey) options.onTaskLoaded(task)
        return
      }
      const requiredRevision = Math.max(options.snapshot.value?.tracker.rev ?? 0, minRevision ?? 0)
      const next = await withCurrentDetailMetrics(taskKey, async () =>
        currentFocusedDetail(retainedDetail, options.projectId.value, taskKey, requiredRevision)
        ?? currentFocusedDetail(options.graphSnapshot(), options.projectId.value, taskKey, requiredRevision)
        ?? await callOperation<TrackerSnapshot>('tracker.get', {
          project_id: options.projectId.value, task_key: taskKey, include_graph: false,
        }),
      )
      if (!options.currentScope() || sequence !== detailSequence || options.currentDetailTaskKey() !== taskKey) return
      if (minRevision !== undefined && next.tracker.rev < minRevision) {
        throw new Error('Task details are older than the change. Use Refresh to retry.')
      }
      patchUsageAfter(next, options.projectId.value, usageVersion)
      const task = next.tasks.find((item) => item.key === taskKey)
      if (!task) throw new Error('This task is no longer available in this project.')
      if (!currentFocusedDetail(next, options.projectId.value, taskKey, 0)) {
        throw new Error('The response did not contain full details for this task.')
      }
      const selectedTicket = options.graphSelectedTicket()
      if (options.graphInspectorVisible() && !next.tickets.some((ticket) => ticket.key === selectedTicket?.key && ticket.task_key === taskKey)) {
        throw new Error('This ticket is no longer available in this task.')
      }
      detailSnapshot.value = next
      retainedDetail = next
      if (options.snapshot.value) options.snapshot.value = mergeFocusedTrackerSnapshot(options.snapshot.value, next)
      if (options.detailTaskKey.value === taskKey) options.onTaskLoaded(task)
    } catch (cause) {
      if (options.currentScope() && sequence === detailSequence && options.currentDetailTaskKey() === taskKey) {
        const refused = options.isServerMode.value && cause instanceof ApiError && [401, 403, 404].includes(cause.status)
        if (refused) {
          detailSnapshot.value = null
          retainedDetail = null
          options.onDetailRefused()
        }
        if (options.isCatalogue.value) {
          detailError.value = refused
            ? 'The selected task is unavailable. Use Refresh to retry.'
            : 'Task details are unavailable. Any displayed snapshot is stale. Use Refresh to retry.'
        } else {
          detailError.value = refused
            ? 'The selected task is unavailable. Use Refresh to retry.'
            : cause instanceof Error ? cause.message : 'Could not load task details.'
        }
      }
    } finally {
      if (options.currentScope() && sequence === detailSequence) detailLoading.value = false
    }
  }

  async function refreshTaskContent(taskKey: string): Promise<TrackerTask> {
    const viewProjectId = options.viewProjectId
    if (!options.currentScope() || options.detailTaskKey.value !== taskKey || !Number.isSafeInteger(viewProjectId) || viewProjectId <= 0) {
      throw new Error('This task is no longer available in this project.')
    }
    const usageVersion = options.isCatalogue.value ? 0 : usageCheckpoint()
    const readFocused = async () => {
      if (!options.currentScope() || options.detailTaskKey.value !== taskKey) {
        throw new Error('This task is no longer available in this project.')
      }
      const [loaded, detail] = await Promise.all([
        options.loadMetricsOnly(),
        callOperation<TrackerSnapshot>('tracker.get', options.isCatalogue.value
          ? { project_id: viewProjectId, task_key: taskKey, projection: 'full', task_index_only: false, include_graph: false }
          : { project_id: viewProjectId, task_key: taskKey, include_graph: false }),
      ])
      if (!options.currentScope() || options.detailTaskKey.value !== taskKey) {
        throw new Error('This task is no longer available in this project.')
      }
      if (!loaded) throw new Error('Could not refresh the board.')
      return detail
    }
    const focused = await (options.isCatalogue.value ? readFocused() : withCurrentDetailMetrics(taskKey, readFocused))
    if (!options.currentScope() || options.detailTaskKey.value !== taskKey) {
      throw new Error('This task is no longer available in this project.')
    }
    if (!options.isCatalogue.value) patchUsageAfter(focused, viewProjectId, usageVersion)
    const task = focused.tasks.find((item) => item.key === taskKey)
    if (!task || (options.isCatalogue.value && (focused.tracker.project_id !== viewProjectId || task.project_id !== viewProjectId))) {
      throw new Error('This task is no longer available in this project.')
    }
    if (options.currentScope() && options.detailTaskKey.value === taskKey) {
      detailSequence += 1
      options.onContentRefreshed()
      detailLoading.value = false
      detailError.value = null
      if (options.snapshot.value) options.snapshot.value = mergeFocusedTrackerSnapshot(options.snapshot.value, focused)
      detailSnapshot.value = focused
      retainedDetail = options.isCatalogue.value ? null : focused
      options.onSyncTask(task)
    }
    return task
  }

  function resetDetail(resetOptions: ResetDetailOptions = {}): void {
    if (resetOptions.clearPendingMetrics) {
      for (const pending of pendingDetailMetrics) {
        pending.tasks.clear()
        pending.tickets.clear()
      }
      pendingDetailMetrics.clear()
    }
    detailSequence += 1
    detailSnapshot.value = null
    if (resetOptions.clearRetained) retainedDetail = null
    detailLoading.value = false
    detailError.value = resetOptions.error ?? null
  }

  return {
    detailSnapshot,
    detailLoading,
    detailError,
    detailTask,
    detailTickets,
    detailTicket,
    patchDetailMetrics,
    patchDetailUsage,
    clearRetainedDetail,
    withCurrentDetailMetrics,
    loadDetail,
    readDetail,
    refreshTaskContent,
    resetDetail,
  }
}
