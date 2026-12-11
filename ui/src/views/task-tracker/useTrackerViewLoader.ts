import { ref, type Ref } from 'vue'
import type { SchemaTrackerMetricDemand } from '@/api'
import { ApiError } from '@/lib/client'
import type { TrackerSnapshot } from '@/lib/task-tracker/types'
import { patchUsageAfter, patchUsageSnapshot, usageCheckpoint, type UsageProjection } from '@/lib/usageUpdates'
import type { ViewMode } from './viewTypes'

export type TrackerLoadOptions = {
  refocus?: boolean
  restartStream?: boolean
  quiet?: boolean
  minRevision?: number
  taskKeys?: string[]
  metricsOnly?: boolean
}

export type TrackerIndexMetricDemand = Required<SchemaTrackerMetricDemand>

interface LoadRequest {
  options: TrackerLoadOptions
  obtainedRevision?: number
  metricsInvalidated?: boolean
  promise: Promise<boolean>
  resolve: (result: boolean) => void
}

export interface UseTrackerViewLoaderOptions {
  projectId: Readonly<Ref<number>>
  isCatalogue: Readonly<Ref<boolean>>
  isServerMode: Readonly<Ref<boolean>>
  viewMode: Readonly<Ref<ViewMode>>
  detailTaskKey: Readonly<Ref<string>>
  detailTicketKey: Readonly<Ref<string>>
  mapTaskKey: Readonly<Ref<string>>
  currentScope: () => boolean
  currentDetailTaskKey: () => string
  readIndex: (metricDemand: TrackerIndexMetricDemand, signal: AbortSignal) => Promise<TrackerSnapshot>
  clearRetainedDetail: () => void
  invalidateGraphMetrics: () => void
  setGraphMetricDemandKeys: (keys: string[]) => void
  patchDetailMetrics: (next: TrackerSnapshot) => void
  patchDetailUsage: (next: UsageProjection) => void
  patchGraphUsage: (next: UsageProjection) => void
  onSnapshotAccepted: (loadOptions: TrackerLoadOptions) => void
  onScopeRefused: () => void
  loadMap: (refocus?: boolean, minRevision?: number, force?: boolean) => Promise<void>
  loadDetail: (taskKey: string, minRevision?: number) => Promise<void>
}

export function useTrackerViewLoader(options: UseTrackerViewLoaderOptions) {
  const snapshot = ref<TrackerSnapshot | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  let loadSequence = 0
  let activeLoad: LoadRequest | null = null
  let trailingLoad: LoadRequest | null = null
  let loadController: AbortController | null = null
  let requiredIndexRevision = 0
  let boardMetricKeys: string[] = []
  let metricRefresh: number | null = null
  let receivedUsageBaseline = false
  let metricGeneration = 0

  function setBoardMetricDemand(keys: string[]): void {
    if (options.viewMode.value !== 'board' || JSON.stringify(keys) === JSON.stringify(boardMetricKeys)) return
    boardMetricKeys = keys
    if (options.viewMode.value === 'board') {
      metricGeneration++
      scheduleMetricRefresh()
    }
  }

  function setGraphMetricDemand(keys: string[]): void {
    options.setGraphMetricDemandKeys(keys)
    if (options.viewMode.value === 'graph') scheduleMetricRefresh()
  }

  function scheduleMetricRefresh(): void {
    if (metricRefresh !== null || !options.currentScope()) return
    // Join reveal/resize/filter and stream bursts in one settling window.
    metricRefresh = window.setTimeout(() => {
      metricRefresh = null
      if (!options.currentScope()) return
      if (options.viewMode.value === 'board') {
        void load({ quiet: true, restartStream: false, metricsOnly: true })
      } else {
        void options.loadMap(false, undefined, true)
        if (options.detailTaskKey.value && options.detailTaskKey.value !== options.mapTaskKey.value) {
          void load({ quiet: true, restartStream: false, metricsOnly: true })
        }
      }
    }, 32)
  }

  function refreshUsage(next?: UsageProjection): void {
    if (options.isCatalogue.value) return
    if (!options.currentScope() || !next) return
    if (next.projection === 'ui') {
      const scope = next.projects?.find((item) => item.project_id === options.projectId.value)
      if (!scope || next.scope_complete !== true || next.project_id !== options.projectId.value || next.scope !== 'project') {
        error.value = 'Live work scope is unavailable. Use Refresh to retry.'
        return
      }
      const initial = !receivedUsageBaseline
      receivedUsageBaseline = true
      if (!initial) {
        metricGeneration++
        options.invalidateGraphMetrics()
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
    options.patchDetailUsage(next)
    options.patchGraphUsage(next)
  }

  function load(loadOptions: TrackerLoadOptions = {}): Promise<boolean> {
    if (!options.projectId.value || !options.currentScope()) return Promise.resolve(false)
    if (!loadOptions.metricsOnly && loadOptions.minRevision === undefined) options.clearRetainedDetail()
    if (!loadOptions.metricsOnly && !loadOptions.quiet) options.invalidateGraphMetrics()
    if (loadOptions.minRevision !== undefined) requiredIndexRevision = Math.max(requiredIndexRevision, loadOptions.minRevision)
    if (loadOptions.minRevision !== undefined && snapshot.value && snapshot.value.tracker.rev >= loadOptions.minRevision) {
      if (!loadOptions.metricsOnly) {
        void refreshInspection(loadSequence, options.detailTaskKey.value, loadOptions.refocus, loadOptions.taskKeys, loadOptions.minRevision)
      }
      return Promise.resolve(true)
    }
    // A failed read does not erase an accepted revision. Manual retry must
    // obtain it before dropping settled optimistic state.
    if (requiredIndexRevision > (snapshot.value?.tracker.rev ?? 0)) {
      loadOptions = { ...loadOptions, minRevision: requiredIndexRevision }
    }
    if (activeLoad) {
      // A known revision can reuse the obtained response, even if its read
      // began before the save/event. Only an older response needs another read.
      if (loadOptions.minRevision !== undefined) {
        activeLoad.options.minRevision = Math.max(activeLoad.options.minRevision ?? 0, loadOptions.minRevision)
        activeLoad.options.taskKeys = activeLoad.options.taskKeys && loadOptions.taskKeys
          ? [...new Set([...activeLoad.options.taskKeys, ...loadOptions.taskKeys])]
          : undefined
        if (!loadOptions.quiet) loading.value = true
        return activeLoad.promise
      }
      // Unversioned invalidations and explicit refresh still request latest data.
      if (!trailingLoad) trailingLoad = createLoadRequest(loadOptions)
      else trailingLoad.options = {
        refocus: trailingLoad.options.refocus || loadOptions.refocus,
        restartStream: trailingLoad.options.restartStream !== false || loadOptions.restartStream !== false,
        quiet: trailingLoad.options.quiet === true && loadOptions.quiet === true,
        metricsOnly: trailingLoad.options.metricsOnly === true && loadOptions.metricsOnly === true,
      }
      return trailingLoad.promise
    }
    const request = createLoadRequest(loadOptions)
    void runLoad(request)
    return request.promise
  }

  function createLoadRequest(loadOptions: TrackerLoadOptions): LoadRequest {
    let resolve!: (result: boolean) => void
    const promise = new Promise<boolean>((done) => { resolve = done })
    return { options: loadOptions, promise, resolve }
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
        if (options.currentScope()) void runLoad(next)
        else next.resolve(false)
      }
    }
  }

  async function loadOnce(request: LoadRequest): Promise<boolean> {
    const loadOptions = request.options
    const sequence = ++loadSequence
    const usageVersion = options.isCatalogue.value ? 0 : usageCheckpoint()
    const requestedMetrics = metricGeneration
    const controller = new AbortController()
    loadController = controller
    const timeout = setTimeout(() => controller.abort(new DOMException('Refresh timed out', 'TimeoutError')), 15000)
    if (!loadOptions.quiet || !snapshot.value) loading.value = true
    try {
      const next = await options.readIndex({
        task_keys: [...new Set([
          ...(!options.isCatalogue.value && options.detailTaskKey.value ? [options.detailTaskKey.value] : []),
          ...(options.viewMode.value === 'board' ? boardMetricKeys : []),
        ])].slice(0, 199),
        ticket_keys: !options.isCatalogue.value && options.detailTicketKey.value ? [options.detailTicketKey.value] : [],
      }, controller.signal)
      if (controller.signal.aborted || !options.currentScope() || sequence !== loadSequence) return false
      if (next.tracker.project_id !== options.projectId.value || next.tasks.some((task) => task.project_id !== options.projectId.value)) {
        throw new Error('The board response scope did not match the requested project.')
      }
      if (next.tracker.rev < (snapshot.value?.tracker.rev ?? 0)) {
        throw new Error('The board response is older than the current view. Use Refresh to retry.')
      }
      request.obtainedRevision = next.tracker.rev
      request.metricsInvalidated = requestedMetrics !== metricGeneration
      if (request.metricsInvalidated) return true
      // Do not publish a response known to predate the accepted mutation, or
      // refresh focused readers from it. runLoad obtains the required revision.
      if (loadOptions.minRevision !== undefined && next.tracker.rev < loadOptions.minRevision) return true
      if (!options.isCatalogue.value) patchUsageAfter(next, options.projectId.value, usageVersion)
      snapshot.value = next
      error.value = null
      options.patchDetailMetrics(next)
      options.onSnapshotAccepted(loadOptions)
      const detailKey = options.currentDetailTaskKey()
      // Focused readers own their loading/error state. A slow inspector must
      // not hold the project refresh queue or a completed Board edit open.
      if (!options.isCatalogue.value && !loadOptions.metricsOnly) {
        void refreshInspection(sequence, detailKey, loadOptions.refocus, loadOptions.taskKeys, loadOptions.minRevision)
      }
      if (options.isCatalogue.value && detailKey && !loadOptions.metricsOnly) {
        void options.loadDetail(detailKey)
      }
      return options.currentScope() && sequence === loadSequence
    } catch (cause) {
      if (options.currentScope() && sequence === loadSequence) {
        if (options.isServerMode.value && cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
          snapshot.value = null
          options.onScopeRefused()
        }
        error.value = options.isCatalogue.value
          ? 'Work is unavailable. Any displayed snapshot is stale. Use Refresh to retry.'
          : cause instanceof Error ? cause.message : 'Could not load work.'
      }
      return false
    } finally {
      clearTimeout(timeout)
      if (loadController === controller) loadController = null
      if (options.currentScope() && sequence === loadSequence) loading.value = false
    }
  }

  async function refreshInspection(
    sequence: number,
    detailKey: string,
    refocus?: boolean,
    taskKeys?: string[],
    minRevision?: number,
  ): Promise<void> {
    try {
      if (options.viewMode.value === 'graph' && (!taskKeys?.length || taskKeys.includes(options.mapTaskKey.value))) {
        await options.loadMap(refocus, minRevision)
      }
      if (!options.currentScope() || sequence !== loadSequence) return
      if (detailKey && options.currentDetailTaskKey() === detailKey && (!taskKeys?.length || taskKeys.includes(detailKey))) {
        await options.loadDetail(detailKey, minRevision)
      }
    } catch (cause) {
      if (options.currentScope() && sequence === loadSequence) {
        error.value = cause instanceof Error ? cause.message : 'Could not refresh task details.'
      }
    }
  }

  function clearLoadStatus(): void {
    loading.value = false
    error.value = null
  }

  function dispose(): void {
    if (metricRefresh !== null) {
      window.clearTimeout(metricRefresh)
      metricRefresh = null
    }
    loadController?.abort()
    trailingLoad?.resolve(false)
    trailingLoad = null
    loading.value = false
    loadSequence += 1
  }

  return {
    snapshot,
    loading,
    error,
    setBoardMetricDemand,
    setGraphMetricDemand,
    scheduleMetricRefresh,
    refreshUsage,
    load,
    runLoad,
    loadOnce,
    clearLoadStatus,
    dispose,
  }
}
