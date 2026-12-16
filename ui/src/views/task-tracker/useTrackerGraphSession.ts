import { computed, onBeforeUnmount, ref, type ComputedRef, type Ref } from 'vue'
import type { Edge, EdgeMouseEvent, NodeMouseEvent } from '@xyflow/vue'

import { trackerStatus } from '@/design/status'
import { callOperation } from '@/lib/operations'
import { ApiError } from '@/lib/client'
import { graphFocusFor, graphItemFromNodeId } from '@/lib/task-tracker/graphFocus'
import { createTrackerFlowProjector, type TrackerVueNodeData } from '@/lib/task-tracker/graphModel'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import type {
  TrackerSelectedItem,
  TrackerSnapshot,
  TrackerStatus,
} from '@/lib/task-tracker/types'

import type { GraphBlockFilter, TaskProgressRow, TrackerGraphTicketSelection } from './viewTypes'
import { useTrackerGraphViewport } from './useTrackerGraphViewport'
import { useTrackerLiveUpdates } from './useTrackerLiveUpdates'
import { patchUsageSnapshot, patchUsageAfter, usageCheckpoint } from '@/lib/usageUpdates'
import type { UsageProjection } from '@/lib/usageUpdates'
import {
  buildFilteredTrackerSnapshot,
  countStatuses,
  isGraphBlockedTicket,
  currentTaskTicket,
  selectGraphVisibleTickets,
} from './viewModel'

interface TrackerReloadOptions {
  refocus?: boolean
  restartStream?: boolean
  quiet?: boolean
  minRevision?: number
  taskKeys?: string[]
}

interface UseTrackerGraphSessionOptions {
  projectId: Readonly<Ref<number>>
  activeTaskKey: Ref<string>
  liveTaskKey?: Readonly<Ref<string>>
  activeTaskRow: ComputedRef<TaskProgressRow | null>
  snapshot: Readonly<Ref<TrackerSnapshot | null>>
  reload: (options?: TrackerReloadOptions) => Promise<void>
  refreshUsage?: (updates?: UsageProjection) => void
  onDenied: (cause: ApiError) => void
}

export function useTrackerGraphSession(options: UseTrackerGraphSessionOptions) {
  const { projectId, activeTaskKey, activeTaskRow, snapshot, reload } = options
  const graphSnapshot = ref<TrackerSnapshot | null>(null)
  const loading = ref(false)
  const statusFilters = ref<TrackerStatus[]>([])
  const blockFilters = ref<GraphBlockFilter[]>([])
  const selected = ref<TrackerSelectedItem | null>(null)
  const selectedEdgeId = ref<string | null>(null)
  const selectedNodeFocusId = ref<string | null>(null)
  const detailPanelOpen = ref(false)
  let requestSeq = 0
  let graphRead: { taskKey: string; promise: Promise<TrackerSnapshot | null> } | null = null
  let metricKeys: string[] = []
  let acceptedDemand = ''
  let metricEpoch = 0
  let acceptedEpoch = -1
  let lastReadInvalidated = false
  let retired = false
  const graphFailure = ref<{ key: string; message: string } | null>(null)
  const metricError = computed(() => graphFailure.value?.key === activeTaskKey.value ? graphFailure.value.message : null)
  let readAt = ''
  function retireData() {
    requestSeq++
    graphRead = null
    graphSnapshot.value = null
    graphFailure.value = null
    readAt = ''
    loading.value = false
    metricKeys = []
    invalidateMetrics()
    clearFocus()
    stopStatusStream()
  }
  onBeforeUnmount(() => { retired = true; requestSeq++ })
  function invalidateMetrics(): void { metricEpoch++ }
  function metricsAreCurrent(): boolean { return acceptedEpoch === metricEpoch && acceptedDemand === JSON.stringify(metricKeys) }
  function setMetricDemand(keys: string[]): void { metricKeys = keys.slice(0, 199) }
  const {
    liveError,
    feedState,
    recentNodeIds,
    restart: restartStatusStream,
    stop: stopStatusStream,
  } = useTrackerLiveUpdates({
    projectId,
    activeTaskKey: options.liveTaskKey ?? activeTaskKey,
    reload: (minRevision, taskKeys) => {
      if (minRevision === undefined) invalidateMetrics()
      return reload({ refocus: false, restartStream: false, quiet: true, minRevision, taskKeys })
    },
    refreshUsage: options.refreshUsage,
  })

  const focusedGraph = computed(() => {
    const activeKey = activeTaskRow.value?.key
    if (
      activeKey &&
      graphSnapshot.value?.tasks.length === 1 &&
      graphSnapshot.value.tasks[0].key === activeKey
    ) {
      return graphSnapshot.value
    }
    return null
  })

  const tickets = computed(() => {
    if (focusedGraph.value) return focusedGraph.value.tickets
    return activeTaskRow.value?.tickets ?? snapshot.value?.tickets ?? []
  })

  const graphDataAvailable = computed(() => {
    const row = activeTaskRow.value
    if (!row) return false
    return Boolean(focusedGraph.value) || row.tickets.length > 0 || row.totalCount === 0
  })
  const statusCounts = computed(() => {
    if (graphDataAvailable.value) {
      return countStatuses(tickets.value.map((ticket) => ticket.status))
    }
    const counts = countStatuses([])
    const summary = activeTaskRow.value?.task.ticket_summary
    for (const status of Object.keys(trackerStatus) as TrackerStatus[]) {
      counts[status] = summary?.status_counts[status] ?? 0
    }
    return counts
  })
  const statusRows = computed(() =>
    (Object.entries(trackerStatus) as Array<[TrackerStatus, { label: string }]>).map(
      ([key, definition]) => ({ key, label: definition.label, count: statusCounts.value[key] }),
    ),
  )
  const blockedCount = computed(() =>
    graphDataAvailable.value
      ? tickets.value.filter((ticket) => isGraphBlockedTicket(ticket)).length
      : (activeTaskRow.value?.blockedCount ?? 0),
  )
  const graphTicketCount = computed(() =>
    graphDataAvailable.value ? tickets.value.length : (activeTaskRow.value?.totalCount ?? 0),
  )
  const blockRows = computed<Array<{ key: GraphBlockFilter; label: string; count: number }>>(() => [
    { key: 'blocked', label: 'Blocked', count: blockedCount.value },
    { key: 'open', label: 'Open', count: Math.max(0, graphTicketCount.value - blockedCount.value) },
  ])
  const filtersActive = computed(
    () => statusFilters.value.length > 0 || blockFilters.value.length > 0,
  )
  const visibleTickets = computed(() =>
    selectGraphVisibleTickets(tickets.value, {
      statuses: statusFilters.value,
      blocks: blockFilters.value,
    }),
  )
  const filteredSnapshot = computed<TrackerSnapshot | null>(() => {
    const activeTask = activeTaskRow.value?.task ?? null
    return buildFilteredTrackerSnapshot(
      snapshot.value,
      activeTask,
      visibleTickets.value,
      focusedGraph.value,
    )
  })
  const currentNodeId = computed(() => {
    const current = currentTaskTicket(activeTaskRow.value?.task, visibleTickets.value)
    return current ? `ticket:${current.key}` : null
  })
  const selectedTicket = computed<TrackerGraphTicketSelection | null>(() =>
    selected.value?.kind === 'ticket'
      ? (tickets.value.find((ticket) => ticket.key === selected.value?.key) ?? null)
      : null,
  )
  const relationFocus = computed(() =>
    graphFocusFor(filteredSnapshot.value?.graph ?? null, {
      edgeId: selectedEdgeId.value,
      nodeId: selectedNodeFocusId.value,
    }),
  )
  const relationFocusActive = computed(
    () => relationFocus.value.edgeIds.size > 0 || relationFocus.value.nodeIds.size > 1,
  )
  const activeNodeIds = computed(() => {
    const nodeIds = new Set<string>()
    if (selectedNodeFocusId.value) nodeIds.add(selectedNodeFocusId.value)
    if (selectedTicket.value) nodeIds.add(`ticket:${selectedTicket.value.key}`)
    for (const ticket of tickets.value) {
      if (ticket.status === 'in-progress') nodeIds.add(`ticket:${ticket.key}`)
    }
    if (!nodeIds.size) {
      const firstOpenTicket = tickets.value.find(
        (ticket) => !isTerminalTrackerStatus(ticket.status) && !isGraphBlockedTicket(ticket),
      )
      if (firstOpenTicket) nodeIds.add(`ticket:${firstOpenTicket.key}`)
    }
    return nodeIds
  })
  const primaryFocusNodeId = computed(() => Array.from(activeNodeIds.value)[0] ?? null)
  const focusNodeIds = computed(() => {
    const graph = filteredSnapshot.value?.graph ?? null
    if (!graph) return []
    if (relationFocus.value.nodeIds.size) return Array.from(relationFocus.value.nodeIds)
    const primaryNodeId = primaryFocusNodeId.value
    if (!primaryNodeId) return []
    const focus = graphFocusFor(graph, { nodeId: primaryNodeId, edgeId: null })
    return Array.from(new Set([primaryNodeId, ...focus.nodeIds]))
  })
  const flowRenderKey = computed(() =>
    [
      activeTaskRow.value?.key ?? 'empty',
      statusFilters.value.join(',') || 'all-status',
      blockFilters.value.join(',') || 'all-block',
    ].join(':'),
  )
  const viewportStorageKey = computed(() =>
    [
      'stackos',
      'tracker-graph',
      projectId.value,
      activeTaskRow.value?.key ?? 'empty',
      statusFilters.value.join(',') || 'all-status',
      blockFilters.value.join(',') || 'all-block',
    ].join(':'),
  )
  const {
    viewport,
    refocusKey,
    requestRefocus,
    restore: restoreViewport,
    onReady: onViewportReady,
    onChange: onViewportChange,
  } = useTrackerGraphViewport({
    storageKey: viewportStorageKey,
    refocusScopeKey: flowRenderKey,
  })
  const projectFlow = createTrackerFlowProjector()
  const flow = computed(() =>
    filteredSnapshot.value
      ? projectFlow(filteredSnapshot.value, {
          selected: selected.value,
          highlightedNodeIds: relationFocus.value.nodeIds,
          highlightedEdgeIds: relationFocus.value.edgeIds,
          selectedNodeId: relationFocus.value.selectedNodeId,
          upstreamNodeIds: relationFocus.value.upstreamNodeIds,
          upstreamEdgeIds: relationFocus.value.upstreamEdgeIds,
          downstreamNodeIds: relationFocus.value.downstreamNodeIds,
          downstreamEdgeIds: relationFocus.value.downstreamEdgeIds,
          activeEdgeId: relationFocus.value.activeEdgeId,
          activeNodeIds: activeNodeIds.value,
          recentNodeIds: recentNodeIds.value,
          spotlight: relationFocusActive.value,
        })
      : { nodes: [], edges: [] as Edge[], warnings: [] },
  )
  const fitOnInit = computed(() => flow.value.nodes.length > 0 && flow.value.nodes.length <= 12)
  const ticketStatLabel = computed(() => {
    if (!graphDataAvailable.value) {
      const count = activeTaskRow.value?.totalCount ?? 0
      return `${count} indexed ${pluralize('ticket', count)}`
    }
    return filtersActive.value
      ? `${visibleTickets.value.length}/${tickets.value.length} tickets visible`
      : `${tickets.value.length} ${pluralize('ticket', tickets.value.length)}`
  })
  const edgeStatLabel = computed(() => {
    if (!graphDataAvailable.value) return 'dependencies pending'
    return filtersActive.value
      ? `${flow.value.edges.length} visible ${pluralize('dependency', flow.value.edges.length)}`
      : `${flow.value.edges.length} ${pluralize('dependency', flow.value.edges.length)}`
  })
  const selectedEdge = computed(
    () =>
      filteredSnapshot.value?.graph?.edges.find((edge) => edge.id === selectedEdgeId.value) ?? null,
  )
  const selectionLabel = computed(() => {
    if (selectedEdgeId.value) return 'Selected relation'
    if (selectedNodeFocusId.value || selectedTicket.value) return 'Selected ticket'
    return ''
  })
  const selectionVisible = computed(
    () =>
      Boolean(selectedTicket.value) || Boolean(selectedEdgeId.value || selectedNodeFocusId.value),
  )
  const selectionStats = computed(() => {
    const stats = []
    const dependencies = relationFocus.value.upstreamNodeIds.size
    if (dependencies) {
      stats.push(`${dependencies} ${pluralize('dependency', dependencies)}`)
    }
    if (relationFocus.value.downstreamNodeIds.size) {
      stats.push(`${relationFocus.value.downstreamNodeIds.size} unblocked next`)
    }
    return stats
  })

  async function loadFocusedGraph(
    taskKey: string,
    loadOptions: { refocus?: boolean; minRevision?: number; force?: boolean } = {},
  ): Promise<TrackerSnapshot | null> {
    if (retired) return null
    if (graphSnapshot.value?.tasks[0]?.key !== taskKey && graphRead?.taskKey !== taskKey) metricKeys = []
    if (graphRead?.taskKey === taskKey) {
      const next = await graphRead.promise
      if (retired || activeTaskKey.value !== taskKey) return null
      if (lastReadInvalidated) return loadFocusedGraph(taskKey, { ...loadOptions, force: true })
      if (!next) return null
      if (acceptedDemand !== JSON.stringify(metricKeys) || next.tracker.rev < (loadOptions.minRevision ?? 0)) return loadFocusedGraph(taskKey, { ...loadOptions, force: false })
      return next
    }
    if (!loadOptions.force && !metricError.value && loadOptions.minRevision === undefined && graphSnapshot.value?.tasks[0]?.key === taskKey
      && graphSnapshot.value.tracker.rev >= (snapshot.value?.tracker.rev ?? 0)
      && metricsAreCurrent()) return graphSnapshot.value
    const covered = () => graphSnapshot.value?.tasks[0]?.key === taskKey && graphSnapshot.value.tracker.rev >= loadOptions.minRevision!
      && metricsAreCurrent()
    if (!loadOptions.force && loadOptions.minRevision !== undefined) {
      if (covered()) return graphSnapshot.value
      while (graphRead?.taskKey === taskKey) {
        const next = await graphRead.promise
        if (!next) return null
        if (covered()) return graphSnapshot.value
      }
    }
    const read = { taskKey, promise: readFocusedGraph(taskKey, loadOptions) }
    graphRead = read
    try { return await read.promise } finally { if (graphRead === read) graphRead = null }
  }

  async function readFocusedGraph(
    taskKey: string,
    loadOptions: { refocus?: boolean; minRevision?: number },
  ): Promise<TrackerSnapshot | null> {
    if (!validProjectId(projectId.value) || !taskKey) {
      graphSnapshot.value = null
      return null
    }
    const currentRequest = ++requestSeq
    const requestedEpoch = metricEpoch
    lastReadInvalidated = false
    const requestedProject = projectId.value
    const requestedDemand = [...metricKeys]
    const usageVersion = usageCheckpoint()
    loading.value = true
    try {
      const nextGraph = await callOperation<TrackerSnapshot>('tracker.get', {
        project_id: projectId.value,
        task_key: taskKey,
        include_graph: true,
        projection: 'ui', metric_demand: { task_keys: [taskKey], ticket_keys: requestedDemand },
      })
      if (currentRequest !== requestSeq || requestedProject !== projectId.value || activeTaskKey.value !== taskKey) return null
      if (requestedEpoch !== metricEpoch || JSON.stringify(requestedDemand) !== JSON.stringify(metricKeys)) {
        lastReadInvalidated = true
        return null
      }
      if (nextGraph.tracker.project_id !== requestedProject || nextGraph.tasks.length !== 1
        || nextGraph.tasks.some(task => task.project_id !== requestedProject || task.key !== taskKey)
        || nextGraph.tickets.some(ticket => ticket.project_id !== requestedProject || ticket.task_key !== taskKey)) {
        throw new Error('The task graph response scope did not match the requested task.')
      }
      if (loadOptions.minRevision !== undefined && nextGraph.tracker.rev < loadOptions.minRevision) throw new Error('The task graph is older than the change. Use Refresh to retry.')
      if (nextGraph.tracker.rev < (snapshot.value?.tracker.rev ?? 0)) {
        lastReadInvalidated = true
        return null
      }
      patchUsageAfter(nextGraph, projectId.value, usageVersion)
      graphSnapshot.value = nextGraph
      readAt = new Date().toLocaleTimeString()
      graphFailure.value = null
      acceptedDemand = JSON.stringify(requestedDemand)
      acceptedEpoch = requestedEpoch
      if (loadOptions.refocus) requestRefocus()
      return nextGraph
    } catch (cause) {
      if (currentRequest === requestSeq && requestedProject === projectId.value && activeTaskKey.value === taskKey) {
        if (cause instanceof ApiError && [401, 403].includes(cause.status)) {
          options.onDenied(cause)
          return null
        }
        if (cause instanceof ApiError && cause.status === 404) {
          graphSnapshot.value = null
          clearFocus()
        }
        const stale = focusedGraph.value && readAt ? ` Showing the last read from ${readAt}.` : ''
        const message = cause instanceof Error ? cause.message : 'Could not load the task graph.'
        graphFailure.value = { key: taskKey, message: message + stale }
      }
      return null
    } finally {
      if (currentRequest === requestSeq) loading.value = false
    }
  }

  function applyFilters(statuses: TrackerStatus[], blocks: GraphBlockFilter[]): void {
    const previous = flowRenderKey.value
    statusFilters.value = statuses
    blockFilters.value = blocks
    if (previous === flowRenderKey.value) return
    if (!restoreViewport()) requestRefocus()
    clearFocus()
  }

  function onNodeClick(event: NodeMouseEvent): void {
    event.event.stopPropagation()
    selectedEdgeId.value = null
    detailPanelOpen.value = false
    const data = event.node.data as TrackerVueNodeData
    if (!data?.itemKind || data.itemKey.startsWith('link:')) return
    selectedNodeFocusId.value = event.node.id
    selected.value = { kind: data.itemKind, key: data.itemKey }
  }

  function onEdgeClick(event: EdgeMouseEvent): void {
    event.event.stopPropagation()
    selectedEdgeId.value = event.edge.id
    selectedNodeFocusId.value = null
    detailPanelOpen.value = false
    selected.value = null
    const target = graphItemFromNodeId(event.edge.target)
    if (target?.kind === 'ticket') selected.value = target
  }

  function onCanvasClick(event: MouseEvent): void {
    const target = event.target instanceof Element ? event.target : null
    if (
      target?.closest(
        [
          '.vue-flow__node',
          '.vue-flow__edge',
          '.vue-flow__controls',
          '.vue-flow__minimap',
          '.tracker-graph-selection__actions',
        ].join(', '),
      )
    ) {
      return
    }
    clearFocus()
  }

  function clearFocus(): void {
    selectedEdgeId.value = null
    selectedNodeFocusId.value = null
    selected.value = null
    detailPanelOpen.value = false
  }

  function openSelectedDetail(): void {
    if (selectedTicket.value) detailPanelOpen.value = true
  }

  return {
    retireData,
    patchUsage: (next: UsageProjection) => patchUsageSnapshot(graphSnapshot.value, next),
    graphSnapshot,
    loading,
    graphDataAvailable,
    statusFilters,
    blockFilters,
    viewport,
    refocusKey,
    selected,
    selectedEdgeId,
    selectedNodeFocusId,
    detailPanelOpen,
    liveError,
    metricError,
    feedState,
    tickets,
    statusRows,
    blockRows,
    filtersActive,
    selectedTicket,
    flowRenderKey,
    flow,
    fitOnInit,
    focusNodeIds,
    primaryFocusNodeId,
    ticketStatLabel,
    edgeStatLabel,
    selectedEdge,
    selectionLabel,
    selectionVisible,
    selectionStats,
    loadFocusedGraph,
    setMetricDemand,
    invalidateMetrics, metricsAreCurrent,
    currentNodeId,
    applyFilters,
    restoreViewport,
    onViewportReady,
    onViewportChange,
    restartStatusStream,
    stopStatusStream,
    onNodeClick,
    onEdgeClick,
    onCanvasClick,
    openSelectedDetail,
    clearFocus,
  }
}

function validProjectId(projectId: number): boolean {
  return Boolean(projectId) && !Number.isNaN(projectId)
}

function pluralize(label: string, count: number): string {
  return count === 1 ? label : label === 'dependency' ? 'dependencies' : `${label}s`
}
