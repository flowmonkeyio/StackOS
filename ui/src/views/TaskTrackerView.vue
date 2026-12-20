<script setup lang="ts">
import { computed, nextTick, provide, reactive, ref, useId } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter, type LocationQuery, type LocationQueryRaw } from 'vue-router'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import DeliveryCapacityControl from './home/DeliveryCapacityControl.vue'
import { UiButton, UiCallout, UiConfirmDialog, UiEmptyState, UiIcon, UiIconButton, UiLoadingState, UiPageShell, UiSegmentedControl } from '@/components/ui'
import { callOperation } from '@/lib/operations'
import { ApiError, formatApiError } from '@/lib/client'
import { patchUsageSnapshot, patchUsageAfter, usageCheckpoint } from '@/lib/usageUpdates'
import type { UsageProjection } from '@/lib/usageUpdates'
import { boardColumnStatus, resolveStatus } from '@/design/status'
import type { TrackerSnapshot, TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import TaskTrackerCommandPanel from './task-tracker/TaskTrackerCommandPanel.vue'
import TrackerBoardPanel from './task-tracker/TrackerBoardPanel.vue'
import RunAbortDialog from '@/components/domain/RunAbortDialog.vue'
import { provideTaskRunAbort, taskRunAbortTarget } from '@/composables/useRunAbort'
import TrackerGraphPanel from './task-tracker/TrackerGraphPanel.vue'
import TrackerTaskDetailDialog from './task-tracker/TrackerTaskDetailDialog.vue'
import TrackerTicketDetailPanel from './task-tracker/TrackerTicketDetailPanel.vue'
import TrackerWarningSummary from './task-tracker/TrackerWarningSummary.vue'
import { useTrackerExecutionContexts } from './task-tracker/useTrackerExecutionContexts'
import { useTrackerGraphSession } from './task-tracker/useTrackerGraphSession'
import { useTaskActivity } from './task-tracker/useTaskActivity'
import { useTaskResults } from './task-tracker/useTaskResults'
import { useStackOsResourcesStore } from '@/stores/stackosResources'
import type { LibrarySource } from '@/lib/librarySources'
import type { ViewMode } from './task-tracker/viewTypes'
import { buildAssigneeOptions, buildTaskProgressRows, buildWorkflowOptions, groupTicketsByTask, mergeFocusedTrackerSnapshot, projectBoardRows } from './task-tracker/viewModel'
import { boardFiltersFromEntry, clearBoardFilters, readBoardFilters, removeBoardFilter, saveBoardFilters, updateBoardDisplay, updateBoardFilter } from './task-tracker/boardFilters'
import type { BoardFilterClause, BoardFilterField, BoardFilterState } from './task-tracker/boardFilters'
import { useTaskBoardEdits } from './task-tracker/useTaskBoardEdits'
import { useTaskDeliveryControl } from './task-tracker/useTaskDeliveryControl'
import { currentFocusedDetail } from './task-tracker/detailUtils'

const route = useRoute()
const router = useRouter()
const { projectId } = useProjectRouteScope(route)
const viewProjectId = projectId.value
const viewPath = route.path
const snapshot = ref<TrackerSnapshot | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const mapTaskStorageKey = `stackos:work-map-task:${projectId.value}`
const mapTaskKey = ref(queryText(route.query.task) || rememberedMapTask())
const viewMode = computed<ViewMode>(() => route.query.view === 'graph' ? 'graph' : 'board')
const boardFilters = ref(readBoardFilters(viewProjectId))
const boardPanel = ref<InstanceType<typeof TrackerBoardPanel>>()
const commandPanel = ref<InstanceType<typeof TaskTrackerCommandPanel>>()
const boardNavigation = ref({ previous: false, next: false })
const viewOptions = [{ key: 'board', label: 'Board' }, { key: 'graph', label: 'Graph' }]
const detailTaskKey = computed(() => queryText(route.query.detail))
const detailTicketKey = computed(() => queryText(route.query.ticket))
const detailSnapshot = ref<TrackerSnapshot | null>(null)
let retainedDetail: TrackerSnapshot | null = null
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
let detailReadAt = ''
const taskDialog = ref<InstanceType<typeof TrackerTaskDetailDialog> | null>(null)
const detailTask = computed(() => detailSnapshot.value?.tasks.find((task) => task.key === detailTaskKey.value) ?? null)
const detailPending = computed(() => detailLoading.value || (!snapshot.value && loading.value) ||
  Boolean(detailTaskKey.value && !detailTask.value && !detailError.value && !error.value))
const detailTickets = computed(() => detailSnapshot.value?.tickets.filter((ticket) => ticket.task_key === detailTaskKey.value) ?? [])
const detailTicket = computed(() => detailTickets.value.find((ticket) => ticket.key === detailTicketKey.value) ?? null)
const inspectionTaskKey = computed(() => detailTask.value?.project_id === projectId.value ? detailTask.value.key : '')
const activity = reactive(useTaskActivity({ projectId, taskKey: inspectionTaskKey }))
const results = reactive(useTaskResults({ projectId, taskKey: inspectionTaskKey }))
const resultResources = useStackOsResourcesStore()
function inspectResult(source: LibrarySource): void {
  if (source.source_kind === 'resource_record') void resultResources.refreshSchemas(projectId.value)
}
const tasks = computed(() => snapshot.value?.tasks ?? [])
const deliveryDescriptionId = useId()
const control = reactive(useTaskDeliveryControl({ tasks, projectId: viewProjectId, currentScope, refresh: refreshDelivery, restoreFocus: restoreTaskFocus }))
const reconcileRun = provideTaskRunAbort(tasks, refreshRun, restoreTaskFocus)
function restoreTaskFocus() {
  if (!currentScope()) return
  if (detailTaskKey.value) taskDialog.value?.focusTitle?.()
  else if (viewMode.value === 'board') boardPanel.value?.focusBoard?.()
  else commandPanel.value?.focusPicker?.()
}
async function refreshRun(): Promise<boolean> {
  let accepted = await load({ refocus: false, restartStream: false, forceDetail: true })
  // The stream may have queued newer work while this index read was pending.
  while (accepted && currentScope() && activeLoad) accepted = await activeLoad.promise
  return accepted && currentScope()
}
async function refreshDelivery(): Promise<boolean> {
  if (!await refreshRun()) {
    if (currentScope() && detailTask.value) detailError.value = 'Could not check delivery. Retry before continuing work.'
    return false
  }
  // The index and open detail refresh independently. Let the detail replace
  // its actions before the confirmation returns focus to the original menu.
  if (detailRead && detailRead.taskKey === detailTaskKey.value) await detailRead.promise
  return currentScope() && !(detailTaskKey.value && detailError.value)
}
function publishSnapshot(next: TrackerSnapshot | null) {
  snapshot.value = next
  reconcileRun()
}
const ticketsByTask = computed(() => groupTicketsByTask(snapshot.value?.tickets ?? []))
const allTaskRows = computed(() => buildTaskProgressRows(tasks.value, ticketsByTask.value, { search: '', status: 'all', workflow: '', assignee: '' }))
const taskRows = computed(() => projectBoardRows(allTaskRows.value, boardFilters.value))
const boardEdits = useTaskBoardEdits({ rows: taskRows, projectId, currentScope, refresh: async (minRevision) => {
  if (!await load({ restartStream: false, quiet: true, minRevision })) throw new Error('Could not refresh the board.')
} })
const activeTaskRow = computed(() => allTaskRows.value.find((row) => row.key === mapTaskKey.value) ?? null)
const taskSelectOptions = computed(() => allTaskRows.value.map((row) => {
  const lifecycle = resolveStatus('tracker', row.task.status)
  const status = row.task.board_column ? boardColumnStatus[row.task.board_column] : lifecycle
  return {
    value: row.key, label: `#${row.id} ${row.task.title}`,
    rightLabel: status.label, rightTone: status.tone,
    rightMeta: `${row.completedCount}/${row.totalCount}`,
    searchText: `${lifecycle.label} ${row.task.status}`,
  }
}))
const workflowOptions = computed(() => buildWorkflowOptions(tasks.value))
const assigneeOptions = computed(() => buildAssigneeOptions(tasks.value, snapshot.value?.tickets ?? []))
const liveTaskKey = computed(() => viewMode.value === 'graph' ? mapTaskKey.value : '')
const graph = useTrackerGraphSession({
  projectId, activeTaskKey: mapTaskKey, liveTaskKey, activeTaskRow, snapshot,
  reload: async (options) => { if (!await load(options)) throw new Error(error.value ?? 'Could not refresh work.') },
  refreshUsage, onDenied: retireWork,
})
provide(usageFeedKey, computed(() => ({ ...graph.feedState.value,
  status: graph.feedState.value.status === 'live' && (!snapshot.value || error.value || graph.liveError.value || (viewMode.value === 'graph' && graph.metricError.value))
    ? 'reconnecting' as const : graph.feedState.value.status,
})))
const {
  loading: graphLoading, graphDataAvailable, statusFilters: graphStatusFilters, blockFilters: graphBlockFilters,
  viewport: graphViewport, refocusKey: graphRefocusKey, liveError, statusRows: graphStatusRows, blockRows: graphBlockRows,
  filtersActive: graphFiltersActive, selectedTicket: graphSelectedTicket, flowRenderKey, flow, fitOnInit: graphFitOnInit,
  focusNodeIds: graphFocusNodeIds, primaryFocusNodeId: primaryGraphFocusNodeId, ticketStatLabel: graphTicketStatLabel,
  edgeStatLabel: graphEdgeStatLabel, selectedEdge: graphSelectedEdge, selectionLabel: graphSelectionLabel,
  selectionVisible: graphSelectionVisible, selectionStats: graphSelectionStats,
  detailPanelOpen: graphDetailPanelOpen,
} = graph
const graphInspectorVisible = computed(() => viewMode.value === 'graph' && graphDetailPanelOpen.value && !detailTaskKey.value && !detailTicketKey.value)
const graphDetailTask = computed(() => detailSnapshot.value?.tasks.find(task => task.key === graphSelectedTicket.value?.task_key) ?? null)
const graphDetailTicket = computed(() => detailSnapshot.value?.tickets.find(ticket => ticket.key === graphSelectedTicket.value?.key && ticket.task_key === graphSelectedTicket.value?.task_key) ?? null)
function currentDetailTaskKey(): string {
  return detailTaskKey.value || (graphInspectorVisible.value ? graphSelectedTicket.value?.task_key ?? '' : '')
}
function openGraphDetail(): void {
  graph.openSelectedDetail()
  const taskKey = currentDetailTaskKey()
  if (taskKey) void loadDetail(taskKey)
}
function toggleGraphDetail(open: boolean) {
  graphDetailPanelOpen.value = open
  if (!open && !detailTaskKey.value) clearInspection()
}
const graphPending = computed(() => graphLoading.value && !graphDataAvailable.value)
const contexts = useTrackerExecutionContexts({ projectId })
let contextExpanded = false
function setContextDemand(open: boolean): void {
  contextExpanded = open
  if (open && detailTask.value) void contexts.load(detailTask.value, true)
}
const {
  contexts: taskContexts, artifacts: taskContextArtifacts, pageInfo: taskContextPageInfo,
  artifactPageInfo: taskContextArtifactPageInfo, loading: taskContextLoading, error: taskContextError,
} = contexts
let loadSequence = 0
let detailSequence = 0
let alive = true
let graphOrigin: HTMLElement | null = null
let detailOrigin: HTMLElement | null = null
let accessGeneration = 0
const lastAccepted = ref('')
type LoadOptions = { refocus?: boolean; restartStream?: boolean; quiet?: boolean; minRevision?: number; taskKeys?: string[]; metricsOnly?: boolean; forceDetail?: boolean }
interface LoadRequest { options: LoadOptions; obtainedRevision?: number; metricsInvalidated?: boolean; promise: Promise<boolean>; resolve: (result: boolean) => void }
let activeLoad: LoadRequest | null = null
let trailingLoad: LoadRequest | null = null
let loadController: AbortController | null = null
let requiredIndexRevision = 0
let boardMetricKeys: string[] = []
let metricRefresh: number | null = null
let receivedUsageBaseline = false
let metricGeneration = 0
type PendingDetailMetrics = {
  taskKey: string
  tasks: Map<string, { rev: number; item: TrackerTask }>
  tickets: Map<string, { rev: number; item: TrackerTicket }>
}
const pendingDetailMetrics = new Set<PendingDetailMetrics>()
function setBoardMetricDemand(keys: string[]): void {
  if (viewMode.value !== 'board' || JSON.stringify(keys) === JSON.stringify(boardMetricKeys)) return
  boardMetricKeys = keys
  if (viewMode.value === 'board') { metricGeneration++; scheduleMetricRefresh() }
}
function setGraphMetricDemand(keys: string[]): void {
  graph.setMetricDemand(keys)
  if (viewMode.value === 'graph') scheduleMetricRefresh()
}
function scheduleMetricRefresh(): void {
  if (metricRefresh !== null || !currentScope() || !snapshot.value) return
  // Join reveal/resize/filter and stream bursts in one settling window.
  metricRefresh = window.setTimeout(() => {
    metricRefresh = null
    if (!currentScope() || !snapshot.value) return
    if (viewMode.value === 'board') void load({ quiet: true, restartStream: false, metricsOnly: true })
    else {
      void loadMap(false, undefined, true)
      if (detailTaskKey.value && detailTaskKey.value !== mapTaskKey.value) void load({ quiet: true, restartStream: false, metricsOnly: true })
    }
  }, 32)
}
function patchDetailMetrics(next: TrackerSnapshot): void {
  const demand = next.metric_demand
  if (next.projection === 'ui' && !demand) return
  const updates = {
    tasks: next.tasks.filter(task => !demand || demand.task_keys.includes(task.key)),
    tickets: next.tickets.filter(ticket => !demand || demand.ticket_keys.includes(ticket.key)),
  }
  patchUsageSnapshot(detailSnapshot.value, updates)
  patchUsageSnapshot(retainedDetail, updates)
  for (const pending of pendingDetailMetrics) {
    for (const item of updates.tasks) if (item.key === pending.taskKey) pending.tasks.set(item.key, { rev: next.tracker.rev, item })
    for (const item of updates.tickets) if (item.task_key === pending.taskKey) pending.tickets.set(item.key, { rev: next.tracker.rev, item })
  }
}
async function withCurrentDetailMetrics(taskKey: string, read: () => Promise<TrackerSnapshot>): Promise<TrackerSnapshot> {
  // Lightweight stream frames invalidate demand without carrying metrics.
  // Retain only patches accepted while this primary read is pending, so its
  // full content cannot roll current usage (including explicit nulls) backward.
  const pending: PendingDetailMetrics = { taskKey, tasks: new Map(), tickets: new Map() }
  pendingDetailMetrics.add(pending)
  try {
    const next = await read()
    patchUsageSnapshot(next, {
      tasks: [...pending.tasks.values()].filter(update => update.rev >= next.tracker.rev).map(update => update.item),
      tickets: [...pending.tickets.values()].filter(update => update.rev >= next.tracker.rev).map(update => update.item),
    })
    return next
  } finally { pendingDetailMetrics.delete(pending) }
}
function refreshUsage(next?: UsageProjection): void {
  if (!currentScope() || !next) return
  if (next.projection === 'ui') {
    const scope = next.projects?.find(scope => scope.project_id === projectId.value)
    if (!scope || next.scope_complete !== true || next.project_id !== projectId.value || next.scope !== 'project') {
      error.value = 'Live work scope is unavailable. Use Refresh to retry.'
      return
    }
    const initial = !receivedUsageBaseline
    receivedUsageBaseline = true
    if (!initial) {
      metricGeneration++
      graph.invalidateMetrics()
    }
    if (scope.rev > (snapshot.value?.tracker.rev ?? -1)) {
      void load({ quiet: true, restartStream: false, minRevision: scope.rev })
    }
    if (!initial) {
      scheduleMetricRefresh()
    }
    return
  }
  patchUsageSnapshot(snapshot.value, next)
  patchUsageSnapshot(detailSnapshot.value, next)
  graph.patchUsage(next)
}

function currentScope(): boolean {
  return alive && projectId.value === viewProjectId && route.path === viewPath
}

function load(options: LoadOptions = {}): Promise<boolean> {
  if (!projectId.value || !currentScope()) return Promise.resolve(false)
  if (!options.metricsOnly && options.minRevision === undefined) retainedDetail = null
  if (!options.metricsOnly && !options.quiet) graph.invalidateMetrics()
  if (options.minRevision !== undefined) requiredIndexRevision = Math.max(requiredIndexRevision, options.minRevision)
  if (options.minRevision !== undefined && snapshot.value && snapshot.value.tracker.rev >= options.minRevision) {
    if (!options.metricsOnly) void refreshInspection(loadSequence, detailTaskKey.value, options.refocus, options.taskKeys, options.minRevision)
    return Promise.resolve(true)
  }
  // A failed read does not erase an accepted revision. Manual retry must
  // obtain it before dropping settled optimistic state.
  if (requiredIndexRevision > (snapshot.value?.tracker.rev ?? 0)) options = { ...options, minRevision: requiredIndexRevision }
  if (activeLoad) {
    // A known revision can reuse the obtained response, even if its read
    // began before the save/event. Only an older response needs another read.
    if (options.minRevision !== undefined) {
      activeLoad.options.minRevision = Math.max(activeLoad.options.minRevision ?? 0, options.minRevision)
      activeLoad.options.taskKeys = activeLoad.options.taskKeys && options.taskKeys
        ? [...new Set([...activeLoad.options.taskKeys, ...options.taskKeys])] : undefined
      if (!options.quiet) loading.value = true
      return activeLoad.promise
    }
    // Unversioned invalidations and explicit refresh still request latest data.
    if (!trailingLoad) trailingLoad = loadRequest(options)
    else trailingLoad.options = {
      refocus: trailingLoad.options.refocus || options.refocus,
      restartStream: trailingLoad.options.restartStream !== false || options.restartStream !== false,
      quiet: trailingLoad.options.quiet === true && options.quiet === true,
      metricsOnly: trailingLoad.options.metricsOnly === true && options.metricsOnly === true,
      forceDetail: trailingLoad.options.forceDetail || options.forceDetail,
    }
    return trailingLoad.promise
  }
  const request = loadRequest(options)
  void runLoad(request)
  return request.promise
}

function loadRequest(options: LoadOptions): LoadRequest {
  let resolve!: (result: boolean) => void
  const promise = new Promise<boolean>(done => { resolve = done })
  return { options, promise, resolve }
}

async function runLoad(request: LoadRequest): Promise<void> {
  activeLoad = request
  let result = false
  try {
    result = await loadOnce(request)
    let previousRevision = -1
    while (result && (request.metricsInvalidated || (request.options.minRevision !== undefined && (snapshot.value?.tracker.rev ?? -1) < request.options.minRevision))) {
      // A changed demand/usage generation requires a current read, even if
      // its tracker revision is unchanged. Only a usable response can prove
      // that the server made no progress toward the required revision.
      if (!request.metricsInvalidated && (request.obtainedRevision ?? -1) <= previousRevision) {
        error.value = 'The board response is older than the saved change. Use Refresh to retry.'
        result = false
        break
      }
      previousRevision = request.obtainedRevision ?? -1
      result = await loadOnce(request)
    }
  } finally {
    activeLoad = null
    const next = trailingLoad
    trailingLoad = null
    request.resolve(result)
    // Resolve each batch independently so continuing live activity cannot
    // keep an acknowledged edit waiting for the stream to become quiet.
    if (next) {
      if (currentScope()) void runLoad(next)
      else next.resolve(false)
    }
  }
}

async function loadOnce(request: LoadRequest): Promise<boolean> {
  const options = request.options
  const sequence = ++loadSequence
  const usageVersion = usageCheckpoint()
  const requestedMetrics = metricGeneration
  const controller = new AbortController()
  loadController = controller
  const timeout = setTimeout(() => controller.abort(new DOMException('Refresh timed out', 'TimeoutError')), 15000)
  if (!options.quiet || !snapshot.value) loading.value = true
  try {
    const next = await callOperation<TrackerSnapshot>('tracker.get', {
      project_id: projectId.value, task_index_only: true, include_graph: false,
      projection: 'ui', metric_demand: {
        task_keys: [...new Set([...(detailTaskKey.value ? [detailTaskKey.value] : []), ...(viewMode.value === 'board' ? boardMetricKeys : [])])].slice(0, 199),
        ticket_keys: detailTicketKey.value ? [detailTicketKey.value] : [],
      },
    }, { signal: controller.signal })
    if (controller.signal.aborted || !currentScope() || sequence !== loadSequence) return false
    if (next.tracker.project_id !== projectId.value || next.tasks.some(task => task.project_id !== projectId.value)) throw new Error('The board response scope did not match the requested project.')
    if (next.tracker.rev < (snapshot.value?.tracker.rev ?? 0)) throw new Error('The board response is older than the current view. Use Refresh to retry.')
    request.obtainedRevision = next.tracker.rev
    request.metricsInvalidated = requestedMetrics !== metricGeneration
    if (request.metricsInvalidated) return true
    // Do not publish a response known to predate the accepted mutation, or
    // refresh focused readers from it. runLoad obtains the required revision.
    if (options.minRevision !== undefined && next.tracker.rev < options.minRevision) return true
    patchUsageAfter(next, projectId.value, usageVersion)
    publishSnapshot(next)
    lastAccepted.value = new Date().toLocaleTimeString()
    error.value = null
    patchDetailMetrics(next)
    boardEdits.reconcile()
    if (viewMode.value === 'graph') mapTaskKey.value = resolveMapTaskKey()
    else if (!queryText(route.query.task)) mapTaskKey.value = validRememberedMapTask()
    // Start the stream while this accepted request still owns the current scope.
    // Awaited map/detail work must never restart a stream after scope disposal.
    if (options.restartStream !== false && !mapNeedsCanonicalRoute()) graph.restartStatusStream()
    const detailKey = currentDetailTaskKey()
    // Focused readers own their loading/error state. A slow inspector must
    // not hold the project refresh queue or a completed Board edit open.
    if (!options.metricsOnly) void refreshInspection(sequence, detailKey, options.refocus, options.taskKeys, options.minRevision, options.forceDetail)
    return currentScope() && sequence === loadSequence
  } catch (cause) {
    if (currentScope() && sequence === loadSequence) {
      if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) retireWork(cause)
      else error.value = formatApiError(cause, 'Could not load work.')
    }
    return false
  } finally {
    clearTimeout(timeout)
    if (loadController === controller) loadController = null
    if (currentScope() && sequence === loadSequence) loading.value = false
  }
}

async function refreshInspection(sequence: number, detailKey: string, refocus?: boolean, taskKeys?: string[], minRevision?: number, forceDetail = false): Promise<void> {
  const generation = accessGeneration
  try {
    if (forceDetail && detailKey) void loadDetail(detailKey, minRevision, true)
    if (viewMode.value === 'graph' && (!taskKeys?.length || taskKeys.includes(mapTaskKey.value))) await loadMap(refocus, minRevision, forceDetail)
    // Metric-only index reads may finish while the graph is loading.
    if (!currentScope() || generation !== accessGeneration || !snapshot.value) return
    if (!forceDetail && detailKey && currentDetailTaskKey() === detailKey && (!taskKeys?.length || taskKeys.includes(detailKey))) await loadDetail(detailKey, minRevision)
  } catch (cause) {
    if (currentScope() && sequence === loadSequence) error.value = cause instanceof Error ? cause.message : 'Could not refresh task details.'
  }
}

async function loadMap(refocus?: boolean, minRevision?: number, force = false): Promise<void> {
  if (!currentScope() || !activeTaskRow.value || viewMode.value !== 'graph') return
  const taskKey = mapTaskKey.value
  try { window.sessionStorage.setItem(mapTaskStorageKey, mapTaskKey.value) } catch { /* Storage may be unavailable. */ }
  if (queryText(route.query.task) !== mapTaskKey.value) {
    await router.replace({ query: { ...route.query, task: mapTaskKey.value } })
    return
  }
  const restored = graph.restoreViewport()
  const focused = await graph.loadFocusedGraph(taskKey, { refocus: refocus ?? !restored, minRevision, force })
  if (!currentScope() || viewMode.value !== 'graph' || mapTaskKey.value !== taskKey || queryText(route.query.task) !== taskKey) return
  if (focused && snapshot.value) {
    patchDetailMetrics(focused)
    publishSnapshot(mergeFocusedTrackerSnapshot(snapshot.value, focused))
  }
}

let detailRead: { taskKey: string; promise: Promise<void> } | null = null
function clearInspection() {
  detailSequence++
  detailRead = null
  detailReadAt = ''
  detailSnapshot.value = null
  contextExpanded = false
  taskDialog.value?.syncTask?.(null)
  detailError.value = null
  detailLoading.value = false
  results.reset()
  activity.reset()
  void contexts.load(null)
}

function retireWork(cause: ApiError) {
  if (!currentScope()) return
  control.retire()
  accessGeneration++
  loadSequence++
  loadController?.abort()
  trailingLoad?.resolve(false)
  trailingLoad = null
  loading.value = false
  if (metricRefresh !== null) window.clearTimeout(metricRefresh)
  metricRefresh = null
  boardMetricKeys = []
  receivedUsageBaseline = false
  graph.retireData()
  boardEdits.stop()
  publishSnapshot(null)
  retainedDetail = null
  lastAccepted.value = ''
  clearInspection()
  error.value = formatApiError(cause, 'Access to work is unavailable.')
  detailError.value = error.value
}

function retryDetail() {
  if (!snapshot.value) void load()
  else if (detailTaskKey.value) void loadDetail(detailTaskKey.value, undefined, !!detailTask.value?.delivery)
}

async function loadDetail(taskKey: string, minRevision?: number, force = false): Promise<void> {
  if (!force && minRevision === undefined && detailRead?.taskKey === taskKey) return detailRead.promise
  const covered = () => detailSnapshot.value?.tasks[0]?.key === taskKey && detailSnapshot.value.tracker.rev >= minRevision!
  if (!force && minRevision !== undefined) {
    if (covered()) return
    while (detailRead?.taskKey === taskKey) {
      await detailRead.promise
      if (!currentScope() || currentDetailTaskKey() !== taskKey || covered()) return
    }
  }
  const read = { taskKey, promise: readDetail(taskKey, minRevision, force) }
  detailRead = read
  try { await read.promise } finally { if (detailRead === read) detailRead = null }
}

async function readDetail(taskKey: string, minRevision?: number, force = false): Promise<void> {
  if (!currentScope() || currentDetailTaskKey() !== taskKey) return
  const sequence = ++detailSequence
  const usageVersion = usageCheckpoint()
  detailLoading.value = true
  if (detailSnapshot.value?.tasks[0]?.key !== taskKey) {
    detailError.value = null
    detailSnapshot.value = null
    detailReadAt = ''
    taskDialog.value?.syncTask?.(null)
    results.reset()
    activity.reset()
    void contexts.load(null)
  }
  try {
    const requiredRevision = Math.max(snapshot.value?.tracker.rev ?? 0, minRevision ?? 0)
    const cached = force ? null : currentFocusedDetail(retainedDetail, projectId.value, taskKey, requiredRevision)
      ?? currentFocusedDetail(graph.graphSnapshot.value, projectId.value, taskKey, requiredRevision)
    const next = await withCurrentDetailMetrics(taskKey, async () => cached ?? await callOperation<TrackerSnapshot>('tracker.get', {
      project_id: projectId.value, task_key: taskKey, include_graph: false,
    }, force ? { signal: AbortSignal.timeout(15000) } : undefined))
    if (!currentScope() || sequence !== detailSequence || currentDetailTaskKey() !== taskKey) return
    if (minRevision !== undefined && next.tracker.rev < minRevision) throw new Error('Task details are older than the change. Use Refresh to retry.')
    patchUsageAfter(next, projectId.value, usageVersion)
    const task = next.tasks.find((item) => item.key === taskKey)
    if (!task) throw new Error('This task is no longer available in this project.')
    if (!currentFocusedDetail(next, projectId.value, taskKey, 0)) throw new Error('The response did not contain full details for this task.')
    if (graphInspectorVisible.value && !next.tickets.some(ticket => ticket.key === graphSelectedTicket.value?.key && ticket.task_key === taskKey)) throw new Error('This ticket is no longer available in this task.')
    detailSnapshot.value = next
    detailError.value = null
    detailReadAt = new Date().toLocaleTimeString()
    retainedDetail = next
    if (snapshot.value) publishSnapshot(mergeFocusedTrackerSnapshot(snapshot.value, next))
    if (detailTaskKey.value === taskKey) {
      taskDialog.value?.syncTask?.(task)
      void contexts.load(task, contextExpanded)
      void results.refresh()
      void activity.refresh()
    }
  } catch (cause) {
    if (currentScope() && sequence === detailSequence && currentDetailTaskKey() === taskKey) {
      if (cause instanceof ApiError && [401, 403].includes(cause.status)) {
        retireWork(cause)
        return
      }
      if (cause instanceof ApiError && cause.status === 404) {
        clearInspection()
        retainedDetail = null
      }
      const stale = detailReadAt ? ` Showing the last read from ${detailReadAt}.` : ''
      const reason = cause instanceof DOMException && cause.name === 'TimeoutError'
        ? 'Task details took too long to load.'
        : formatApiError(cause, 'Could not load task details.')
      detailError.value = reason + stale
    }
  } finally {
    if (currentScope() && sequence === detailSequence) detailLoading.value = false
  }
}

async function refreshTaskContent(taskKey: string): Promise<TrackerTask> {
  const usageVersion = usageCheckpoint()
  const generation = accessGeneration
  const focused = await withCurrentDetailMetrics(taskKey, async () => {
    const [loaded, detail] = await Promise.all([
      load({ quiet: true, restartStream: false, metricsOnly: true }),
      callOperation<TrackerSnapshot>('tracker.get', {
        project_id: projectId.value, task_key: taskKey, include_graph: false,
      }).catch(cause => {
        if (generation === accessGeneration && detailTaskKey.value === taskKey &&
          cause instanceof ApiError && [401, 403].includes(cause.status)) retireWork(cause)
        throw cause
      }),
    ])
    if (!loaded || generation !== accessGeneration) throw new Error('Could not refresh the board.')
    return detail
  })
  patchUsageAfter(focused, projectId.value, usageVersion)
  const task = focused.tasks.find((item) => item.key === taskKey)
  if (!task || generation !== accessGeneration || !currentFocusedDetail(focused, projectId.value, taskKey, 0)) throw new Error('This task is no longer available in this project.')
  if (currentScope() && detailTaskKey.value === taskKey) {
    detailSequence += 1
    loading.value = false
    detailLoading.value = false
    error.value = null
    detailError.value = null
    if (snapshot.value) publishSnapshot(mergeFocusedTrackerSnapshot(snapshot.value, focused))
    detailSnapshot.value = focused
    detailReadAt = new Date().toLocaleTimeString()
    retainedDetail = focused
    taskDialog.value?.syncTask?.(task)
  }
  return task
}

// A browser traversal has already moved the address bar by the time the
// guard runs. Veto it immediately while the draft prompt is open, otherwise
// another Back can leave the application. Replay only the accepted traversal.
let traversal = 0
const removeHistoryListener = router.options.history.listen((_to, _from, info) => { traversal = info.delta })
function confirmInspectionLeave() {
  const decision = taskDialog.value?.confirmLeave?.() ?? true
  if (!traversal || typeof decision === 'boolean') return decision
  const delta = traversal
  const current = router.currentRoute.value
  void decision.then(accepted => {
    if (accepted && currentScope() && router.currentRoute.value === current) router.go(delta)
  })
  return false
}

onBeforeRouteUpdate((to, from) => {
  if (to.fullPath !== from.fullPath) control.close()
  const sameTask = to.path === from.path && Boolean(from.query.detail)
    && ['detail', 'view', 'task'].every((key) => to.query[key] === from.query[key])
  if (sameTask && to.query.ticket !== from.query.ticket) {
    taskDialog.value?.prepareInspection?.(queryText(to.query.ticket))
    return true
  }
  if (to.path !== from.path || ['detail', 'ticket', 'view', 'task'].some((key) => to.query[key] !== from.query[key])) {
    return confirmInspectionLeave()
  }
  return true
})
onBeforeRouteLeave(confirmInspectionLeave)

function navigate(changes: LocationQueryRaw, replace = false, parent?: 'task' | 'ticket'): void {
  const query: LocationQueryRaw = { ...route.query, ...changes }
  for (const [key, value] of Object.entries(query)) if (value === '' || value == null) delete query[key]
  const state = parent ? { workParent: parent } : undefined
  void router[replace ? 'replace' : 'push']({ query, state })
}
function setViewMode(mode: ViewMode): void {
  if (mode === viewMode.value) return
  navigate({ view: mode === 'graph' ? 'graph' : undefined, task: mode === 'graph' ? queryText(route.query.task) || undefined : undefined, detail: undefined, ticket: undefined })
}
function selectMapTask(value: string | number | null): void {
  navigate({ task: String(value ?? ''), detail: undefined, ticket: undefined })
}
function openTaskDetail(taskKey: string): void {
  detailOrigin = document.activeElement instanceof HTMLElement ? document.activeElement : null
  navigate({ detail: taskKey, ticket: undefined }, false, 'task')
}
function openTicket(ticket: TrackerTicket): void {
  const stepping = Boolean(detailTicketKey.value)
  navigate({ detail: ticket.task_key, ticket: ticket.key }, stepping,
    !stepping || router.options.history.state.workParent === 'ticket' ? 'ticket' : undefined)
}
function closeInspection(): void {
  // A picker move replaces the ticket visit. A direct URL has no caller to pop.
  const ticket = Boolean(detailTicketKey.value && detailTaskKey.value)
  const { workParent, back } = router.options.history.state
  const fromHome = !ticket && typeof back === 'string' && ['/', `/projects/${projectId.value}`].includes(router.resolve(back).path)
  if (workParent === (ticket ? 'ticket' : 'task') || fromHome) router.back()
  else navigate({ ticket: undefined, detail: ticket ? detailTaskKey.value : undefined }, true)
}
let graphAfterTicket = ''
async function viewDependencies(taskKey: string): Promise<void> {
  const inspecting = Boolean(detailTaskKey.value)
  if (inspecting && detailTicketKey.value && router.options.history.state.workParent === 'ticket') {
    // Pop the nested ticket before replacing its parent task. Back from the
    // graph then returns to the original board instead of a dismissed dialog.
    if (!await (taskDialog.value?.confirmLeave?.() ?? true) || detailTaskKey.value !== taskKey) return
    graphAfterTicket = taskKey
    router.back()
    return
  }
  if (viewMode.value === 'board') {
    graphOrigin = inspecting ? detailOrigin
      : document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  if (inspecting && !detailTicketKey.value && viewMode.value === 'graph' && mapTaskKey.value === taskKey) closeInspection()
  else navigate({ view: 'graph', task: taskKey, detail: undefined, ticket: undefined }, inspecting)
}
function clearFilters(): void {
  setBoardFilters(clearBoardFilters(boardFilters.value))
}
function updateFilter(clause: BoardFilterClause): void {
  setBoardFilters(updateBoardFilter(boardFilters.value, clause))
}
function removeFilter(field: BoardFilterField): void {
  setBoardFilters(removeBoardFilter(boardFilters.value, field))
}
function updateDisplay(changes: Partial<Pick<BoardFilterState, 'completed' | 'hideEmptyColumns'>>): void {
  setBoardFilters(updateBoardDisplay(boardFilters.value, changes))
}
function setBoardFilters(state: BoardFilterState): void {
  if (!currentScope()) return
  boardFilters.value = state
  saveBoardFilters(viewProjectId, state)
}
function consumeBoardEntry(): void {
  if (!currentScope() || !('work_entry' in route.query)) return
  const state = boardFiltersFromEntry(route.query.work_entry)
  if (state) setBoardFilters(state)
  navigate({ work_entry: undefined }, true)
}
function queryText(value: unknown): string { return typeof value === 'string' ? value : '' }
function rememberedMapTask(): string {
  try { return window.sessionStorage.getItem(mapTaskStorageKey) ?? '' } catch { return '' }
}
function validRememberedMapTask(): string {
  const remembered = rememberedMapTask()
  if (!remembered || allTaskRows.value.some((row) => row.key === remembered)) return remembered
  try { window.sessionStorage.removeItem(mapTaskStorageKey) } catch { /* Storage may be unavailable. */ }
  return ''
}
function resolveMapTaskKey(): string {
  // Only called after the project index is accepted; the URL always stays authoritative.
  return queryText(route.query.task) || validRememberedMapTask() || allTaskRows.value[0]?.key || ''
}
function mapNeedsCanonicalRoute(): boolean {
  return viewMode.value === 'graph' && Boolean(activeTaskRow.value) && queryText(route.query.task) !== mapTaskKey.value
}
function isCurrentNavigation(query: LocationQuery): boolean {
  // Consuming the entry intent replaces the route without changing its inspection target.
  return currentScope() && ['view', 'task', 'detail', 'ticket'].every(key => queryText(route.query[key]) === queryText(query[key]))
}
const removeRouteListener = router.afterEach(async (to, from, failure) => {
  traversal = 0
  const requestedGraph = graphAfterTicket
  graphAfterTicket = ''
  if (failure || to.path !== from.path || !currentScope()) return
  if (requestedGraph && from.query.ticket && !to.query.ticket && to.query.detail === requestedGraph) {
    await viewDependencies(requestedGraph)
    return
  }
  consumeBoardEntry()
  if (!to.query.detail && from.query.detail) {
    clearInspection()
    if (to.query.view === from.query.view && to.query.task === from.query.task) {
      const origin = detailOrigin
      void nextTick(() => { if (!detailTaskKey.value && origin?.isConnected) origin.focus({ preventScroll: true }) })
    }
    detailOrigin = null
  }
  if (!snapshot.value) return
  const mapChanged = to.query.view !== from.query.view || to.query.task !== from.query.task
  const previousMapTaskKey = mapTaskKey.value
  if (viewMode.value === 'graph' && mapChanged) {
    mapTaskKey.value = resolveMapTaskKey()
  }
  if (mapTaskKey.value !== previousMapTaskKey) graph.clearFocus()
  if (to.query.detail && to.query.detail !== from.query.detail) graphDetailPanelOpen.value = false
  if (mapChanged && !mapNeedsCanonicalRoute()) graph.restartStatusStream()
  if (viewMode.value === 'graph' && mapChanged) {
    await loadMap()
    if (!isCurrentNavigation(to.query)) return
  }
  if (viewMode.value === 'board' && from.query.view === 'graph') {
    graphDetailPanelOpen.value = false
    const origin = graphOrigin
    graphOrigin = null
    void nextTick(() => {
      if (viewMode.value !== 'board' || detailTaskKey.value) return
      if (origin?.isConnected) origin.focus({ preventScroll: true })
    })
    await load({ restartStream: false, quiet: true, metricsOnly: true })
    if (!isCurrentNavigation(to.query)) return
  }
  if (detailTaskKey.value && to.query.detail !== from.query.detail) await loadDetail(detailTaskKey.value)
})
consumeBoardEntry()
useProjectScopedLoader({
  projectId, load: () => load(),
  onScopeExit: () => {
    alive = false
    for (const pending of pendingDetailMetrics) { pending.tasks.clear(); pending.tickets.clear() }
    pendingDetailMetrics.clear()
    if (metricRefresh !== null) window.clearTimeout(metricRefresh)
    loadController?.abort()
    trailingLoad?.resolve(false)
    trailingLoad = null
    loading.value = false
    boardEdits.stop()
    loadSequence += 1
    detailSequence += 1
    results.reset()
    activity.reset()
    void contexts.load(null)
    graph.stopStatusStream()
    removeHistoryListener()
    removeRouteListener()
  },
})
</script>

<template>
  <UiPageShell
    class="tracker-page-shell"
    :class="{ 'tracker-page-shell--joined': viewMode === 'graph' && activeTaskRow && !graph.metricError.value && !flow.warnings.length }"
    :inert="detailTaskKey || detailTicketKey ? true : undefined"
    :aria-hidden="detailTaskKey || detailTicketKey ? true : undefined"
  >
    <RunAbortDialog />
    <UiConfirmDialog
      :model-value="!!control.selected"
      :title="control.issue ? 'Check delivery status' : control.prompt?.label + '?'"
      :described-by="deliveryDescriptionId"
      :confirm-label="control.issue ? 'Close' : control.prompt?.label"
      :hide-cancel="!!control.issue"
      :loading="control.pending"
      lock-while-loading
      @confirm="control.confirm()"
      @update:model-value="!$event && control.close()"
    >
      <div
        v-if="control.selected"
        :id="deliveryDescriptionId"
        class="space-y-2 text-sm [overflow-wrap:anywhere]"
      >
        <p class="flex items-baseline gap-2">
          <span class="text-fg-muted tabular-nums">#{{ control.selected.id }}</span>
          <span class="font-semibold text-fg-strong">{{ control.selected.title }}</span>
        </p>
        <UiCallout
          v-if="control.issue"
          tone="warning"
          role="alert"
        >
          {{ control.issue }}
        </UiCallout>
        <p
          v-else
          class="grid text-fg-muted"
        >
          <span
            class="col-start-1 row-start-1"
            :class="{ invisible: control.pending }"
          >{{ control.prompt?.description }}</span>
          <span
            class="col-start-1 row-start-1"
            role="status"
          >{{ control.pending ? control.prompt?.progress : '' }}</span>
        </p>
      </div>
    </UiConfirmDialog>
    <ProjectPageHeader
      :project-id="projectId"
      title="Work"
      :breadcrumbs="[{ label: 'Work' }]"
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          aria-label="Refresh work"
          title="Refresh work"
          :loading="loading"
          @click="load({ refocus: false })"
        >
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <DeliveryCapacityControl
          :key="projectId"
          :project-id="projectId"
        />
        <UiSegmentedControl
          :model-value="viewMode"
          label="Work view"
          :options="viewOptions"
          @select="setViewMode(String($event) as ViewMode)"
        />
      </template>
    </ProjectPageHeader>
    <UiCallout
      v-if="error"
      tone="danger"
      density="compact"
      role="alert"
    >
      {{ error }}
      <span v-if="snapshot">Showing the last read from {{ lastAccepted }}.</span>
      <UiButton
        variant="ghost"
        size="sm"
        :disabled="loading"
        @click="load({ refocus: false })"
      >
        Retry
      </UiButton>
    </UiCallout>
    <UiCallout
      v-if="liveError"
      tone="warning"
    >
      {{ liveError }}
    </UiCallout>
    <TaskTrackerCommandPanel
      ref="commandPanel"
      :active-task-key="mapTaskKey"
      :task-options="taskSelectOptions"
      :view-mode="viewMode"
      :board-filters="boardFilters"
      :workflow-options="workflowOptions"
      :assignee-options="assigneeOptions"
      :task-rows-count="taskRows.length"
      :tasks-count="tasks.length"
      :index-available="Boolean(snapshot)"
      :task-available="Boolean(activeTaskRow)"
      :task-id="activeTaskRow?.id"
      :task-status="activeTaskRow?.task.status"
      :completed-count="activeTaskRow?.completedCount"
      :total-count="activeTaskRow?.totalCount"
      :active-execution="activeTaskRow?.task.active_execution"
      :task-agent-stats="activeTaskRow?.task.agent_stats"
      :task-automated="isAutomaticDeliveryTask(activeTaskRow?.task)"
      :task-delivery="taskDeliveryState(activeTaskRow?.task)"
      :abort-target="taskRunAbortTarget(activeTaskRow?.task)"
      :delivery-actions="control.items(activeTaskRow?.task)"
      @refresh="load()"
      @task-select="selectMapTask"
      @update:filter="updateFilter($event)"
      @remove-filter="removeFilter"
      @update:display="updateDisplay"
      @clear="clearFilters"
      @open-task-detail="openTaskDetail(mapTaskKey)"
    >
      <div
        v-if="boardNavigation.previous || boardNavigation.next"
        class="inline-flex gap-1"
      >
        <UiIconButton
          aria-label="Previous column"
          :disabled="!boardNavigation.previous"
          @click="boardPanel?.moveBy(-1)"
        >
          <UiIcon name="chevron-left" />
        </UiIconButton>
        <UiIconButton
          aria-label="Next column"
          :disabled="!boardNavigation.next"
          @click="boardPanel?.moveBy(1)"
        >
          <UiIcon name="chevron-right" />
        </UiIconButton>
      </div>
    </TaskTrackerCommandPanel>
    <UiLoadingState
      v-if="loading && !snapshot"
      label="Loading work…"
      :shape="viewMode === 'board' ? 'summary' : 'detail'"
    />
    <div
      v-show="viewMode === 'board' && Boolean(snapshot)"
      class="tracker-board-workspace"
    >
      <p
        v-if="tasks.length === 0"
        class="text-sm text-fg-muted"
      >
        No tasks yet. Work tracked by agents will appear here.
      </p>
      <p
        v-else-if="taskRows.length === 0"
        class="text-sm text-fg-muted"
      >
        No tasks match these filters.
      </p>
      <TrackerBoardPanel
        ref="boardPanel"
        :delivery-actions="control.items"
        metric-demand-enabled
        :metrics-active="viewMode === 'board'"
        :rows="boardEdits.rows.value"
        :edit-pending="boardEdits.pending.value"
        :edit-pending-columns="boardEdits.pendingColumns.value"
        :edit-error="boardEdits.error.value"
        :interaction-key="`${route.path}:${JSON.stringify(boardFilters)}:${viewMode}`"
        :hide-empty-columns="boardFilters.hideEmptyColumns"
        :selected-task-key="detailTaskKey"
        @navigation="boardNavigation = $event"
        @open-task="openTaskDetail"
        @open-graph="viewDependencies"
        @refresh="load()"
        @move="boardEdits.move"
        @priority="boardEdits.priority($event.taskKey, $event.priority)"
        @place="boardEdits.place($event.taskKey, $event.boardColumn)"
        @metric-demand="setBoardMetricDemand"
      />
    </div>
    <template v-if="viewMode === 'graph' && snapshot">
      <UiEmptyState
        v-if="!activeTaskRow"
        :title="mapTaskKey ? 'Task unavailable' : tasks.length ? 'Choose a task' : 'No tasks yet'"
        :description="!tasks.length
          ? 'Work tracked by agents will appear here.'
          : mapTaskKey ? 'The selected task is no longer available in this project. Choose another task.' : 'Select a task to see its tickets and dependencies.'"
      />
      <template v-else>
        <UiCallout
          v-if="graph.metricError.value"
          :tone="graphDataAvailable ? 'warning' : 'danger'"
          role="alert"
        >
          {{ graph.metricError.value }}
          <UiButton
            size="sm"
            :loading="graphLoading"
            @click="loadMap(undefined, undefined, true)"
          >
            Retry graph
          </UiButton>
        </UiCallout>
        <TrackerWarningSummary
          v-if="graphDataAvailable"
          :warnings="flow.warnings"
        />
        <TrackerGraphPanel
          v-if="!graph.metricError.value || graphDataAvailable"
          :flow="flow"
          :loading="graphPending"
          :flow-id="`tracker-flow-${projectId}`"
          :flow-render-key="flowRenderKey"
          :graph-fit-on-init="graphFitOnInit"
          :focus-node-ids="graphFocusNodeIds"
          :primary-focus-node-id="primaryGraphFocusNodeId"
          :refocus-key="graphRefocusKey"
          :initial-viewport="graphViewport"
          :active-task-title="activeTaskRow.task.title"
          :active-task-available="true"
          :ticket-stat-label="graphTicketStatLabel"
          :edge-stat-label="graphEdgeStatLabel"
          :status-rows="graphStatusRows"
          :status-filters="graphStatusFilters"
          :block-rows="graphBlockRows"
          :block-filters="graphBlockFilters"
          :filters-active="graphFiltersActive"
          :selection-visible="graphSelectionVisible"
          :selection-label="graphSelectionLabel"
          :selected-ticket="graphSelectedTicket"
          :selected-edge-label="graphSelectedEdge?.label ?? null"
          :selection-stats="graphSelectionStats"
          :current-node-id="graph.currentNodeId.value"
          @metric-demand="setGraphMetricDemand"
          @apply-filters="graph.applyFilters"
          @open-task-detail="openTaskDetail(mapTaskKey)"
          @node-click="graph.onNodeClick"
          @edge-click="graph.onEdgeClick"
          @pane-click="graph.onCanvasClick"
          @graph-canvas-click="graph.onCanvasClick"
          @open-selected-detail="openGraphDetail"
          @clear-graph-focus="graph.clearFocus"
          @viewport-change-end="graph.onViewportChange"
          @viewport-ready="graph.onViewportReady"
        />
      </template>
    </template>
    <TrackerTaskDetailDialog
      ref="taskDialog"
      :delivery-actions="control.items(detailTask)"
      :model-value="Boolean(detailTaskKey || detailTicketKey)"
      :task="detailTask"
      :tickets="detailTickets"
      :loading="detailPending"
      :error="snapshot ? detailError : error"
      :ticket-key="detailTicketKey"
      :ticket="detailTicket"
      :can-go-back="Boolean(detailTaskKey)"
      :ticket-error="!snapshot ? error : detailError ?? (!detailPending && !detailTicket ? 'This ticket is no longer available in the selected task.' : null)"
      :refresh-content="refreshTaskContent"
      :contexts="taskContexts"
      :context-artifacts="taskContextArtifacts"
      :context-page-info="taskContextPageInfo"
      :context-artifact-page-info="taskContextArtifactPageInfo"
      :context-loading="taskContextLoading"
      :context-artifacts-loading="contexts.artifactsLoading.value"
      :context-error="taskContextError"
      :activity="activity"
      :results="results"
      :result-resources="resultResources.resources"
      :result-schema-loading="resultResources.schemaLoading"
      :result-schema-error="resultResources.schemaError"
      @context-demand="setContextDemand"
      @update:model-value="!$event && closeInspection()"
      @view-dependencies="viewDependencies"
      @open-ticket="openTicket"
      @back-to-task="closeInspection"
      @retry="retryDetail"
      @more-results="results.more"
      @retry-results="results.retry"
      @more-history="activity.more"
      @retry-history="activity.retry"
      @inspect-result="inspectResult"
    />
    <TrackerTicketDetailPanel
      :model-value="graphInspectorVisible"
      :ticket="graphDetailTicket"
      :parent-task="graphDetailTask"
      :tickets="detailSnapshot?.tickets"
      :loading="detailLoading"
      :error="detailError"
      :title="graphSelectedTicket?.title ?? 'Ticket details'"
      :description="graphSelectedTicket?.key"
      @update:model-value="toggleGraphDetail"
      @retry="openGraphDetail"
    />
  </UiPageShell>
</template>

<style scoped>
.tracker-page-shell { display: flex; flex-direction: column; --space: 14px; }
.tracker-page-shell :deep(.ui-page-header__layout) { align-items: center; }
.tracker-page-shell :deep(.ui-page-header__layout > :first-child) { flex-basis: max-content; }
.tracker-page-shell :deep(.ui-page-header) { padding-bottom: 0; }
.tracker-page-shell :deep(.ui-page-header__actions) { align-items: center; }
.tracker-page-shell--joined > .tracker-command-panel { margin-block-end: 0; --graph-header-radius: var(--radius) var(--radius) 0 0; }
.tracker-page-shell--joined > .tracker-flow-shell { margin-block-start: 0; border-start-start-radius: 0; border-start-end-radius: 0; }
.tracker-board-workspace { display: flex; flex: 1 1 0; min-height: 0; flex-direction: column; container-type: inline-size; }
@media (min-width: 941px) {
  /* Share the remaining desktop height with the actual masthead and rail. */
  :global(.console:has(.tracker-page-shell)) { display: flex; flex-direction: column; height: 100dvh; }
  :global(.console:has(.tracker-page-shell) > .mast) { flex: none; }
  :global(.workspace:has(.tracker-page-shell)) { flex: 1 1 0; min-height: 0; grid-template-rows: minmax(0, 1fr); }
  :global(.workspace main:has(.tracker-page-shell)) { height: 100%; min-height: 0; }
  .tracker-page-shell { height: 100%; min-height: 430px; }
}
@media (max-width: 940px) {
  .tracker-page-shell { --space: 12px; }
  .tracker-board-workspace { flex-basis: clamp(355px, calc(100dvh - 320px), 800px); }
}
</style>
