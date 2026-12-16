<script lang="ts">
import { reactive } from 'vue'

type AnalysisSubmission = { payloadJson: string; inFlight: boolean }
// Keep only the safe queue payload in memory across project route remounts.
// An unknown submission must not become a new intent when the selection changes.
const analysisSubmissions = reactive(new Map<number, AnalysisSubmission>())
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type {
  SchemaFinanceAccessOut,
  SchemaFinanceCommitOut,
  SchemaFinanceContentOut,
  SchemaFinanceProjectionOut,
  SchemaFinanceStatusOut,
  SchemaLocalAgentChatMessageOut,
} from '@/api'
import FinanceLedger from './finance/FinanceLedger.vue'
import FinanceSelectionLoading from './finance/FinanceSelectionLoading.vue'
import FinanceReportActions from './finance/FinanceReportActions.vue'
import { financeStatusMessage } from './finance/financeStatusMessage'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import FinanceFilters from '@/components/finance/FinanceFilters.vue'
import FinanceRecordPanel from '@/components/finance/FinanceRecordPanel.vue'
import FinanceOverview from './finance/FinanceOverview.vue'
import { financeRecordLabel } from './finance/reportingReadiness'
import { useFinanceReport } from './finance/useFinanceReport'
import FinanceReports from './finance/FinanceReports.vue'
import FinanceAnalysisReview from './finance/FinanceAnalysisReview.vue'
import FinanceRequestDialog from './finance/FinanceRequestDialog.vue'
import { insightsModel } from './finance/insightsViewModel'
import { UiButton, UiCallout, UiEmptyState, UiPageShell, UiSidePanel } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { callOperation } from '@/lib/operations'
import { ApiError } from '@/lib/client'
import { useToastsStore } from '@/stores/toasts'
import { useStackOsCatalogStore } from '@/stores/plugins'
import {
  newIntentId,
  object,
  refs,
  snapshotRef,
  text,
  timeframe,
  type FinanceQuery,
} from '@/lib/finance'

const route = useRoute(),
  router = useRouter()
const { projectId } = useProjectRouteScope(route)
const catalog = useStackOsCatalogStore()
const toasts = useToastsStore()
const ledger = ref<InstanceType<typeof FinanceLedger> | null>(null)
const selection = ref<HTMLElement | null>(null)
const pendingHeight = ref<number>()
const pluginDisabled = ref(false),
  enabling = ref(false)
const section = ref('overview'),
  loading = ref(false),
  error = ref(''),
  message = ref('')
const access = ref<SchemaFinanceAccessOut | null>(null)
// Retained access identifies the presentation only. New calls need current validation.
const authorityReady = ref(false)
const projection = ref<SchemaFinanceProjectionOut | null>(null)
const query = ref<FinanceQuery>(initialQuery())
const panelOpen = ref(false),
  recordRef = ref<string | null>(null),
  selectedRow = ref<Record<string, unknown>>({}),
  includedRefs = ref<string[]>([])
const requests = ref<Record<string, unknown>[]>([]),
  selectedRequest = ref<Record<string, unknown> | null>(null)
const requestOpen = ref(false)
const analysis = ref<SchemaFinanceContentOut | null>(null),
  analysisLoading = ref(false),
  analysisKind = ref('opportunities')
let active = true,
  basisInitialized = false,
  scopeSequence = 0,
  querySequence = 0,
  queueSequence = 0,
  analysisSequence = 0
function initialQuery(): FinanceQuery {
  return {
    ...timeframe('year'),
    recognition_basis: 'cash' as FinanceQuery['recognition_basis'],
    date_basis: 'transaction' as FinanceQuery['date_basis'],
    timezone: 'UTC',
    kind: 'all' as FinanceQuery['kind'],
    scope: 'business' as FinanceQuery['scope'],
    sort: 'date' as FinanceQuery['sort'],
    descending: false,
    offset: 0,
    limit: 50,
  }
}
const base = () => ({
  project_id: projectId.value,
  workspace_ref: access.value?.workspace_ref,
  access_generation: access.value?.generation,
})
const insights = computed(() => insightsModel(analysis.value, projection.value))
const queryStale = ref(false)
const currentAuthority = computed(() => authorityReady.value && !loading.value && !queryStale.value)
const filters = ref<InstanceType<typeof FinanceFilters> | null>(null)
const reviewOpen = ref(false)
const queueLoading = ref(false)
const queueError = ref('')
const reviewError = ref('')
const reportAccess = computed(() => access.value?.modes.includes('export') === true)
const period = computed(() => `${query.value.start} – ${query.value.end}`)
const reportAllowed = computed(
  () => currentAuthority.value && access.value?.modes.includes('export') === true,
)
const {
  report,
  reportURL,
  reportText,
  reportLoading,
  reportError,
  reportFormat,
  suspendReport,
  releaseReport,
  loadReport,
} = useFinanceReport(projection, reportAllowed, base, rejectAuthority)
const pendingAnalysis = computed(() => analysisSubmissions.get(projectId.value))
const pendingArguments = computed<Record<string, unknown> | null>(() =>
  pendingAnalysis.value ? JSON.parse(pendingAnalysis.value.payloadJson) : null,
)
const pendingMetadata = computed(() => object(pendingArguments.value?.metadata_json))
const retryAllowed = computed(
  () =>
    reportAllowed.value &&
    pendingMetadata.value.workspace_ref === access.value?.workspace_ref &&
    pendingMetadata.value.access_generation === access.value?.generation,
)
const statusText = computed(() => {
  if (pendingAnalysis.value)
    return pendingAnalysis.value.inFlight
      ? 'Submitting original analysis request…'
      : 'Analysis request submission is unverified'
  if (!selectedRequest.value && queueLoading.value) return 'Checking previous requests…'
  if (!selectedRequest.value && queueError.value) return 'Review history unavailable'
  if (reviewError.value && !analysis.value) return 'Review status unavailable'
  const state = analysis.value?.state
  if (state === 'current') return 'Review complete'
  if (state === 'stale') return 'Previous review · data changed'
  if (state === 'run-started')
    return selectedRequest.value?.run_plan_id ? 'Review in progress' : 'Preparing review'
  return (
    (
      {
        awaiting_agent: 'Awaiting review',
        claimed: 'Review queued',
        'run-created': 'Review queued',
        'run-blocked': 'Review needs attention',
        'run-aborted': 'Review stopped',
        completed_unpublished: 'Review awaiting publication',
        run_unavailable: 'Review status unavailable',
        responded: 'Review awaiting publication',
        failed: 'Review failed',
        ignored: 'Review dismissed',
        claim_expired: 'Review timed out',
        historical_access: 'Previous project data',
        historical_source: 'Previous review · data changed',
        source_unavailable: 'Original data unavailable · request a new review',
        result_unavailable: 'Review result unavailable',
      } as Record<string, string>
    )[state || ''] || (selectedRequest.value ? 'Checking review status' : 'No review requested')
  )
})
function clearContent() {
  queueSequence++
  queueLoading.value = false
  queueError.value = ''
  reviewError.value = ''
  reviewOpen.value = false
  queryStale.value = false
  releaseReport()
  projection.value = null
  requests.value = []
  selectedRequest.value = null
  requestOpen.value = false
  analysis.value = null
  analysisLoading.value = false
  panelOpen.value = false
  recordRef.value = null
  selectedRow.value = {}
  includedRefs.value = []
}
function clearScope() {
  scopeSequence++
  querySequence++
  analysisSequence++
  clearContent()
  access.value = null
  pendingHeight.value = undefined
  authorityReady.value = false
  error.value = ''
  message.value = ''
  loading.value = false
  pluginDisabled.value = false
  enabling.value = false
}
async function loadStatus() {
  if (loading.value) return
  const sequence = ++scopeSequence,
    id = projectId.value
  querySequence++
  analysisSequence++
  queueSequence++
  queueLoading.value = false
  suspendReport()
  analysisLoading.value = false
  loading.value = true
  error.value = ''
  authorityReady.value = false
  pluginDisabled.value = false
  try {
    const status = callOperation<{ data: SchemaFinanceStatusOut }>('finance.status', {
      project_id: id,
      response_mode: 'compact',
    })
    catalog.deferPluginDiscovery(id, status)
    const response = await status
    if (!active || sequence !== scopeSequence || id !== projectId.value) return
    if (
      response.data.project_id !== id ||
      response.data.access.length > 1 ||
      response.data.access.some((row) => row.project_id !== id)
    ) {
      clearScope()
      error.value = 'Project Finance data could not be verified for this project. Refresh to retry.'
      return
    }
    const chosen = response.data.access[0]
    if (chosen?.readiness !== 'ready' || !chosen.modes.includes('read')) {
      const readiness = text(chosen?.readiness || response.data.readiness)
      clearScope()
      pluginDisabled.value = readiness === 'plugin_not_enabled'
      error.value = pluginDisabled.value ? '' : financeStatusMessage(readiness)
      return
    }
    if (
      access.value &&
      canonicalJson([
        access.value.project_id,
        access.value.workspace_ref,
        access.value.generation,
        access.value.backend_key,
        access.value.access_id,
        [...access.value.modes].sort(),
      ]) !==
        canonicalJson([
          chosen.project_id,
          chosen.workspace_ref,
          chosen.generation,
          chosen.backend_key,
          chosen.access_id,
          [...chosen.modes].sort(),
        ])
    )
      clearContent()
    access.value = chosen as SchemaFinanceAccessOut
    authorityReady.value = true
    await loadQuery(query.value, !basisInitialized)
  } catch (cause) {
    if (active && sequence === scopeSequence) {
      const code = cause instanceof ApiError ? text(object(cause.data).finance_code) : ''
      if (code || (cause instanceof ApiError && [401, 403, 404].includes(cause.status)))
        clearScope()
      authorityReady.value = false
      pluginDisabled.value = code === 'plugin_not_enabled'
      error.value = pluginDisabled.value ? '' : financeStatusMessage(code)
    }
  } finally {
    if (active && sequence === scopeSequence) {
      pendingHeight.value = undefined
      loading.value = false
    }
  }
}
async function enableFinance() {
  if (!pluginDisabled.value || enabling.value || loading.value) return
  const id = projectId.value,
    sequence = scopeSequence
  enabling.value = true
  error.value = ''
  try {
    await callOperation('plugin.enable', { project_id: id, plugin_slug: 'finance' })
    if (!active || sequence !== scopeSequence || id !== projectId.value) return
    void catalog.refreshPlugins(id, { silent: true, force: true })
    await loadStatus()
  } catch {
    if (active && sequence === scopeSequence && id === projectId.value)
      error.value =
        'Finance enablement could not be confirmed. Try again, or refresh to check its current status.'
  } finally {
    if (active) enabling.value = false
  }
}
async function loadQuery(value: FinanceQuery, applyApprovedDefault = false) {
  if (!access.value || !authorityReady.value) return
  const sequence = ++querySequence,
    identity = JSON.stringify(base())
  const compatible = canonicalJson(query.value) === canonicalJson(value)
  if (!compatible) {
    clearContent()
    analysisSequence++
  }
  query.value = { ...value }
  loading.value = true
  error.value = ''
  suspendReport()
  const argumentsJson: Record<string, unknown> = { ...value, ...base(), response_mode: 'compact' }
  for (const key of [
    'currency',
    'account_ref',
    'category_ref',
    'counterparty_ref',
    'q',
    'external_project_ref',
  ])
    if (argumentsJson[key] === '') delete argumentsJson[key]
  if (argumentsJson.scope === 'business') delete argumentsJson.external_project_ref
  try {
    const response = await callOperation<{ data: SchemaFinanceProjectionOut }>(
      'finance.query',
      argumentsJson,
    )
    if (!active || sequence !== querySequence || identity !== JSON.stringify(base())) return
    if (applyApprovedDefault) {
      basisInitialized = true
      const defaults = object(response.data.reporting_defaults)
      if (
        ['cash', 'accrual'].includes(text(defaults.recognition_basis)) &&
        ['transaction', 'posting', 'issue', 'cash'].includes(text(defaults.date_basis)) &&
        (defaults.recognition_basis !== value.recognition_basis ||
          defaults.date_basis !== value.date_basis)
      ) {
        await loadQuery({
          ...value,
          recognition_basis: defaults.recognition_basis as FinanceQuery['recognition_basis'],
          date_basis: defaults.date_basis as FinanceQuery['date_basis'],
          offset: 0,
        })
        return
      }
    }
    if (
      projection.value &&
      canonicalJson(snapshotRef(projection.value.snapshot)) !==
        canonicalJson(snapshotRef(response.data.snapshot))
    ) {
      releaseReport()
      includedRefs.value = []
      analysisSequence++
      analysisLoading.value = false
      analysis.value = null
    }
    queryStale.value = false
    projection.value = response.data
  } catch (cause) {
    if (active && sequence === querySequence && identity === JSON.stringify(base())) {
      if (rejectAuthority(cause)) return
      queryStale.value = Boolean(projection.value)
      error.value =
        cause instanceof ApiError && [400, 422].includes(cause.status)
          ? 'Check your filters and apply them again. Use a three-letter currency code, such as USD.'
          : 'Could not load this selection. Try again or adjust your filters.'
    }
  } finally {
    if (active && sequence === querySequence) {
      pendingHeight.value = undefined
      loading.value = false
    }
  }
  if (active && sequence === querySequence && projection.value && !queryStale.value)
    void loadRequests()
}
const { refresh } = useProjectScopedLoader({
  projectId,
  load: loadStatus,
  onScopeExit: () => {
    active = false
    clearScope()
  },
})
function inspect(refValue: string, row: Record<string, unknown> = {}) {
  if (!currentAuthority.value) return
  recordRef.value = refValue
  selectedRow.value = row
  panelOpen.value = true
}
function createEntry() {
  if (!currentAuthority.value || !access.value?.modes.includes('correct')) return
  recordRef.value = null
  selectedRow.value = {}
  panelOpen.value = true
}
async function recordSaved(receipt: SchemaFinanceCommitOut) {
  const refValue = recordRef.value
  const identity = JSON.stringify(base())
  const position = ledger.value?.scrollPosition()
  pendingHeight.value = selection.value?.offsetHeight
  // A verified write retires the previous snapshot even if its refresh fails.
  clearContent()
  toasts.success('Changes saved and verified')
  const refreshed = refresh()
  await nextTick()
  if (document.activeElement === document.body) selection.value?.focus({ preventScroll: true })
  if (!(await refreshed) || !active || identity !== JSON.stringify(base())) return
  await nextTick()
  if (document.activeElement !== document.body && document.activeElement !== selection.value) return
  if (ledger.value) ledger.value.focusRecord(refValue, refs(receipt.changed_refs), position)
  else selection.value?.focus({ preventScroll: true })
}
function drill(dimension: string, group: Record<string, unknown>) {
  if (!currentAuthority.value) return
  includedRefs.value = refs(group.included_record_refs)
  if (text(group.label) === 'Unknown/unassigned') return
  const patch: Partial<FinanceQuery> =
    dimension === 'project'
      ? {
          scope: 'external-project' as FinanceQuery['scope'],
          external_project_ref: text(group.label),
        }
      : { [`${dimension}_ref`]: text(group.label) }
  section.value = 'records'
  void loadQuery({ ...query.value, ...patch, offset: 0 })
}
function rejectAuthority(cause: unknown): boolean {
  if (!(cause instanceof ApiError)) return false
  const code = text(object(cause.data).finance_code)
  const sourceFailure =
    code &&
    ![
      'invalid_query',
      'invalid_comparison',
      'invalid_report_format',
      'unsupported_reporting',
      'writer_busy',
    ].includes(code)
  if (![401, 403, 404].includes(cause.status) && !sourceFailure) return false
  clearScope()
  error.value = 'Project Finance data access or source could not be verified. Refresh to retry.'
  return true
}
function requestInScope(request: Record<string, unknown>, id: unknown) {
  return (
    String(request.id) === String(id) &&
    (request.project_id === undefined || request.project_id === projectId.value) &&
    object(object(request.metadata_json).metadata_json).workspace_ref ===
      access.value?.workspace_ref
  )
}
function rejectRequest(cause: unknown, id?: unknown) {
  if (!(cause instanceof ApiError) || cause.status !== 404 || object(cause.data).finance_code)
    return rejectAuthority(cause)
  if (id == null || String(selectedRequest.value?.id) === String(id)) {
    analysisSequence++
    analysis.value = null
    selectedRequest.value = null
    reviewError.value = ''
    analysisLoading.value = false
    requestOpen.value = false
  }
  requests.value = requests.value.filter((row) => id != null && String(row.id) !== String(id))
  queueError.value =
    'This review request is unavailable. Refresh the request history or choose another review.'
  return true
}
async function loadRequests() {
  if (!access.value || !currentAuthority.value || !reportAccess.value) return
  const queue = ++queueSequence
  const requestedId = text(route.query.analysis)
  queueLoading.value = true
  queueError.value = ''
  const sequence = analysisSequence,
    identity = JSON.stringify(base())
  try {
    const page = await callOperation<{ items: Record<string, unknown>[] }>('agentRequest.list', {
      project_id: projectId.value,
      claimable: false,
      limit: 100,
      response_mode: 'raw',
    })
    if (!active || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
    if (queue !== queueSequence) return
    const pending = analysisSubmissions.get(projectId.value)
    const payload = pending ? JSON.parse(pending.payloadJson) : null
    const verified = payload
      ? page.items.find(
          (row) =>
            (row.project_id === undefined || row.project_id === projectId.value) &&
            row.request_key === `local-agent-chat:${payload.thread_key}:${payload.message_key}` &&
            canonicalJson(object(row.metadata_json).metadata_json) ===
              canonicalJson(payload.metadata_json),
        )
      : undefined
    if (verified) {
      analysisSubmissions.delete(projectId.value)
      message.value = `Original analysis request ${verified.id} verified in Finance. It retains its original project, window and source.`
    }
    requests.value = page.items.filter((row) => requestInScope(row, row.id))
    // Contextual deep links may be older than this bounded queue page.
    // Read the actual request; never infer a tracker task from its identity.
    if (
      /^[1-9]\d*$/.test(requestedId) &&
      !requests.value.some((row) => String(row.id) === requestedId)
    ) {
      const requested = await callOperation<Record<string, unknown>>('agentRequest.get', {
        project_id: projectId.value,
        request_id: Number(requestedId),
        response_mode: 'raw',
      })
      if (!active || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
      if (queue !== queueSequence) return
      if (!requestInScope(requested, requestedId)) throw new Error('Mismatched Finance request')
      requests.value.push(requested)
    }
    const requested =
      (verified && requests.value.find((row) => row.id === verified.id)) ||
      requests.value.find((row) => String(row.id) === requestedId)
    if (requested) {
      selectRequest(String(requested.id))
    }
  } catch (cause) {
    if (
      active &&
      queue === queueSequence &&
      sequence === analysisSequence &&
      identity === JSON.stringify(base())
    ) {
      if (rejectRequest(cause, requestedId || undefined)) return
      queueError.value =
        'Agent queue unavailable. Refresh Finance requests to inspect the original request.'
    }
  } finally {
    if (queue === queueSequence) queueLoading.value = false
  }
}
function canonicalJson(value: unknown): string {
  return JSON.stringify(value, (_key, child) =>
    child && typeof child === 'object' && !Array.isArray(child)
      ? Object.fromEntries(Object.entries(child).sort(([a], [b]) => a.localeCompare(b)))
      : child,
  )
}
function selectRequest(id: string) {
  if (!reportAllowed.value || pendingAnalysis.value?.inFlight) return
  analysisSequence++
  analysisLoading.value = false
  if (id !== String(selectedRequest.value?.id)) analysis.value = null
  selectedRequest.value = requests.value.find((row) => String(row.id) === id) || null
  void refreshAnalysis()
}
async function requestAnalysis() {
  const id = projectId.value
  let submission = analysisSubmissions.get(id)
  if (submission?.inFlight) return
  if (submission) {
    if (!retryAllowed.value) {
      error.value =
        'The original submission is still unverified and its project data identity has changed. Refresh Finance to reconcile it before retrying.'
      return
    }
  } else {
    if (!access.value || !projection.value || loading.value || !reportAllowed.value) return
    if (text(projection.value.query.q) !== '') {
      error.value =
        'Private search text cannot be included in an agent request. Clear search and apply filters before requesting analysis; your current search and timeframe remain selected.'
      return
    }
    const intent = newIntentId(),
      originalQuery = { ...projection.value.query }
    delete originalQuery.q
    submission = {
      inFlight: false,
      payloadJson: JSON.stringify({
        project_id: projectId.value,
        thread_key: 'finance-management',
        message_key: intent,
        sender_ref: 'local-user:operator',
        direction: 'inbound',
        create_request: true,
        text: 'Analyze the selected finance snapshot and return independently reviewed findings.',
        request_title: 'Finance management analysis',
        metadata_json: {
          workspace_ref: access.value.workspace_ref,
          access_generation: access.value.generation,
          source_snapshot: snapshotRef(projection.value.snapshot),
          query: originalQuery,
          analysis_kind: analysisKind.value,
          record_refs: [],
          source_refs: [],
          intent_key: intent,
        },
        response_mode: 'raw',
      }),
    }
    analysisSubmissions.set(id, submission)
    submission = analysisSubmissions.get(id)!
  }
  analysisSequence++
  const identity = JSON.stringify(base()),
    payload = JSON.parse(submission.payloadJson) as Record<string, unknown>
  submission.inFlight = true
  analysisLoading.value = false
  error.value = ''
  message.value = ''
  analysis.value = null
  reviewError.value = ''
  selectedRequest.value = null
  try {
    const response = await callOperation<{ data: SchemaLocalAgentChatMessageOut }>(
      'localAgentChat.createMessage',
      payload,
    )
    const request = response.data.agent_request
    if (!request) throw new Error('No persisted request')
    // Queue reconciliation retires this occurrence before another request can start.
    // Its late acknowledgement must not replace the newer request or its selection.
    if (analysisSubmissions.get(id) !== submission) return
    analysisSubmissions.delete(id)
    if (!active || id !== projectId.value) return
    if (identity !== JSON.stringify(base())) {
      message.value = `Original analysis request ${request.id} saved. Inspect Finance requests for its original project, window and source.`
      return
    }
    selectedRequest.value = request as unknown as Record<string, unknown>
    requests.value = [
      selectedRequest.value,
      ...requests.value.filter((row) => row.id !== request.id),
    ]
    const originalSnapshot = object(object(payload.metadata_json).source_snapshot)
    const historical =
      projection.value &&
      canonicalJson(snapshotRef(projection.value.snapshot)) !== canonicalJson(originalSnapshot)
    analysis.value = historical
      ? ({ state: 'historical_source' } as SchemaFinanceContentOut)
      : ['new', 'pending'].includes(request.status)
        ? ({ state: 'awaiting_agent' } as SchemaFinanceContentOut)
        : null
    await router.replace({ query: { ...route.query, analysis: String(request.id) } })
  } catch (cause) {
    if (
      active &&
      id === projectId.value &&
      analysisSubmissions.get(id) === submission &&
      !(identity === JSON.stringify(base()) && rejectAuthority(cause))
    )
      error.value =
        'Analysis request could not be verified. Retry the retained original request or inspect Finance requests; a new request is paused until this submission is verified.'
  } finally {
    submission.inFlight = false
  }
}
async function refreshAnalysis() {
  if (!selectedRequest.value || !access.value || !reportAllowed.value) return
  const sequence = ++analysisSequence,
    identity = JSON.stringify(base())
  analysisLoading.value = true
  reviewError.value = ''
  const id = selectedRequest.value.id
  let readingRequest = true
  try {
    const request = await callOperation<Record<string, unknown>>('agentRequest.get', {
      project_id: projectId.value,
      request_id: id,
      response_mode: 'raw',
    })
    if (!active || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
    readingRequest = false
    if (!requestInScope(request, id)) {
      analysis.value = null
      throw new Error('Mismatched Finance request')
    }
    selectedRequest.value = request
    requests.value = requests.value.map((row) =>
      String(row.id) === String(request.id) ? request : row,
    )
    const originalQuery = object(object(object(request.metadata_json).metadata_json).query)
    const value = await callOperation<SchemaFinanceContentOut>('finance.report.render', {
      ...originalQuery,
      ...base(),
      format: 'markdown',
      report_kind: 'analysis',
      analysis_request_id: id,
      response_mode: 'raw',
    })
    if (!active || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
    if (value.request_id != null && String(value.request_id) !== String(id)) {
      analysis.value = null
      throw new Error('Mismatched Finance result')
    }
    analysis.value = value
  } catch (cause) {
    if (active && sequence === analysisSequence && identity === JSON.stringify(base())) {
      if (readingRequest ? rejectRequest(cause, id) : rejectAuthority(cause)) return
      reviewError.value =
        'Analysis result unavailable, mismatched or unsupported. Inspect its original request and current project Finance data.'
    }
  } finally {
    if (active && sequence === analysisSequence) analysisLoading.value = false
  }
}
onBeforeUnmount(() => {
  active = false
  clearScope()
})
</script>

<template>
  <UiPageShell class="finance">
    <ProjectPageHeader
      :project-id="projectId"
      title="Finance"
      description="Expenses, income and supporting documents for this project."
    >
      <template #actions>
        <UiButton
          data-test="refresh-finance"
          variant="ghost"
          icon-left="refresh"
          :loading="loading"
          :disabled="enabling || loading"
          @click="refresh"
        >
          Refresh
        </UiButton>
        <template v-if="access">
          <UiButton
            v-if="section === 'overview'"
            data-test="review-finance"
            variant="primary"
            icon-left="tasks"
            :disabled="!projection || !currentAuthority || !reportAccess"
            @click="reviewOpen = true"
          >
            Review finances
          </UiButton>
          <UiButton
            v-else-if="section === 'records'"
            variant="primary"
            icon-left="plus"
            :disabled="!projection || !currentAuthority || !access.modes.includes('correct')"
            @click="createEntry"
          >
            New expense or income
          </UiButton>
          <FinanceReportActions
            v-else
            :allowed="reportAllowed && !!projection"
            :busy="reportLoading"
            :period="period"
            :basis="query.recognition_basis"
            @render="loadReport"
          />
        </template>
      </template>
    </ProjectPageHeader>
    <UiCallout
      v-if="error"
      variant="danger"
      role="alert"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p
            v-if="!access && !pluginDisabled"
            class="font-medium"
          >
            Finance unavailable
          </p>
          {{ error }}
          <p
            v-if="projection && !currentAuthority && !loading"
            role="status"
          >
            Showing the last loaded selection. Refresh to enable actions.
          </p>
        </div>
        <UiButton
          size="sm"
          :disabled="enabling || loading"
          @click="refresh"
        >
          Retry
        </UiButton>
      </div>
    </UiCallout>
    <UiEmptyState
      v-if="pluginDisabled"
      data-test="finance-setup"
      class="finance-panel"
      icon="banknotes"
      title="Set up Finance"
      description="Track expenses and income, keep supporting documents, and review reports. Enabling Finance prepares private local storage for this project and preserves existing records."
    >
      <template #actions>
        <UiButton
          data-test="enable-finance"
          variant="primary"
          :loading="enabling"
          :disabled="enabling || loading"
          @click="enableFinance"
        >
          {{ enabling ? 'Enabling Finance…' : 'Enable Finance' }}
        </UiButton>
      </template>
    </UiEmptyState>

    <p
      v-if="message"
      role="status"
      class="text-sm text-fg-muted"
    >
      {{ message }}
    </p>
    <FinanceSelectionLoading
      v-if="loading && !access"
      :section="section"
      initial
    />
    <template v-if="access">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <TabBar
          class="finance-tabs"
          :tabs="[
            { key: 'overview', label: 'Overview' },
            { key: 'records', label: 'Expenses & income' },
            { key: 'reports', label: 'Reports' },
          ]"
          :active-key="section"
          aria-label="Finance views"
          @change="section = $event"
        />
        <div
          class="finance-state text-sm text-fg-muted"
          role="status"
        >
          <template v-if="loading && projection">
            Refreshing this selection…
          </template>
          <template
            v-else-if="
              !loading &&
                section === 'overview' &&
                reportAccess &&
                (selectedRequest || queueError || queueLoading)
            "
          >
            {{ statusText }}
          </template>
        </div>
      </div>
      <FinanceFilters
        ref="filters"
        :key="access.access_id + ':' + access.generation"
        :query="query"
        :disabled="!authorityReady || loading"
        :show-search="section === 'records'"
        :filter-options="projection?.filter_options"
        @apply="loadQuery"
      />
      <UiCallout
        v-if="pendingAnalysis && reportAccess"
        variant="warning"
        role="status"
      >
        <p>
          {{ pendingAnalysis.inFlight ? 'Submitting' : 'Unverified submission for' }} your review
          for {{ text(object(pendingMetadata.query).start) }} through
          {{ text(object(pendingMetadata.query).end) }}. Retry checks the original request before
          creating another review.
        </p>
        <div class="flex flex-wrap gap-2 mt-2">
          <UiButton
            :disabled="pendingAnalysis.inFlight || !retryAllowed"
            @click="requestAnalysis"
          >
            Retry original analysis request
          </UiButton>
          <UiButton
            :disabled="!currentAuthority"
            @click="requestOpen = true"
          >
            Inspect Finance requests
          </UiButton>
        </div>
        <p
          v-if="currentAuthority && !retryAllowed"
          class="text-sm"
        >
          The original project data identity has changed. Refresh to reconcile its persisted request
          in Finance before retrying.
        </p>
      </UiCallout>
      <section
        ref="selection"
        :style="pendingHeight ? { minHeight: pendingHeight + 'px' } : undefined"
        tabindex="-1"
        class="min-h-[440px] min-w-0 space-y-4"
        aria-label="Finance selected view"
        :aria-busy="loading"
      >
        <FinanceSelectionLoading
          v-if="loading && !projection"
          :class="{ 'sticky top-4': pendingHeight }"
          :section="section"
        />
        <UiEmptyState
          v-else-if="!projection"
          class="finance-panel"
          icon="search"
          title="Selection unavailable"
          description="Adjust your filters or refresh to try this selection again."
        />
        <template v-else>
          <UiCallout
            v-if="
              section === 'overview' &&
                query.recognition_basis === 'accrual' &&
                query.date_basis === 'issue' &&
                projection.coverage.state !== 'complete'
            "
            variant="warning"
          >
            Invoice amounts are incomplete. Check missing invoice dates in Expenses &amp; income.
          </UiCallout>
          <FinanceOverview
            v-if="section === 'overview'"
            :projection="projection"
            :disabled="!currentAuthority"
            :review-allowed="reportAllowed"
            @inspect="includedRefs = $event"
            @record="inspect"
            @drill="drill"
            @records="section = 'records'"
            @review="reviewOpen = true"
          />
          <FinanceLedger
            v-else-if="section === 'records'"
            ref="ledger"
            :projection="projection"
            :query="query"
            :current-authority="currentAuthority"
            :read-only="!access.modes.includes('correct')"
            :record-ref="panelOpen ? recordRef : null"
            @apply="loadQuery"
            @inspect="inspect"
            @period="filters?.openPeriod()"
          />
          <FinanceReports
            v-else
            :period="period"
            :report="report"
            :report-url="reportURL"
            :report-text="reportText"
            :report-error="reportError"
            :report-loading="reportLoading"
            :report-allowed="reportAllowed"
            :access="reportAccess"
            @retry="loadReport(reportFormat)"
            @records="section = 'records'"
          />
        </template>
      </section>
      <template v-if="projection">
        <UiSidePanel
          :model-value="!!includedRefs.length"
          title="Included records"
          size="lg"
          :description="`${includedRefs.length} ${includedRefs.length === 1 ? 'record' : 'records'}`"
          @update:model-value="includedRefs = []"
        >
          <UiButton
            v-for="refValue in includedRefs"
            :key="refValue"
            class="finance-included"
            variant="ghost"
            align="start"
            icon-right="chevron-right"
            :disabled="!currentAuthority"
            @click="
              inspect(
                refValue,
                projection.rows.find((row) => row.record_ref === refValue),
              )
            "
          >
            {{ financeRecordLabel(projection, refValue) }}
          </UiButton>
          <template #footer>
            <UiButton @click="includedRefs = []">
              Close
            </UiButton>
          </template>
        </UiSidePanel>
        <FinanceAnalysisReview
          v-if="section === 'overview' && reportAccess"
          v-model="reviewOpen"
          v-model:analysis-kind="analysisKind"
          :period="period"
          :private-search="!!text(projection.query.q)"
          :selected-request="selectedRequest"
          :requests="requests"
          :status-text="statusText"
          :insights="insights"
          :analysis="analysis"
          :report-allowed="reportAllowed"
          :loading="loading"
          :analysis-loading="analysisLoading"
          :queue-loading="queueLoading"
          :review-error="reviewError || error"
          :queue-error="queueError"
          :pending-analysis="!!pendingAnalysis"
          :retry-allowed="retryAllowed && !pendingAnalysis?.inFlight"
          @request="requestAnalysis"
          @refresh="refreshAnalysis"
          @reload="loadRequests"
          @inspect-request="requestOpen = true"
          @select-request="selectRequest"
          @inspect="inspect($event)"
          @clear-search="loadQuery({ ...query, q: null, offset: 0 })"
        />
        <FinanceRequestDialog
          v-if="currentAuthority && requestOpen && reportAccess"
          :key="`${projectId}:${selectedRequest?.id ?? 'queue'}`"
          :project-id="projectId"
          :workspace-ref="access.workspace_ref"
          :request-id="selectedRequest ? Number(selectedRequest.id) : null"
          :requests="requests"
          :queue-error="queueError"
          :queue-loading="queueLoading"
          @close="requestOpen = false"
          @refresh="loadRequests"
          @denied="rejectRequest"
        />
      </template>
      <FinanceRecordPanel
        v-if="projection"
        v-model="panelOpen"
        :project-id="projectId"
        :access="access"
        :authority-current="currentAuthority"
        :snapshot="projection.snapshot"
        :record-ref="recordRef"
        :reporting="object(selectedRow.reporting)"
        :exponent="
          typeof object(selectedRow.amount).exponent === 'number'
            ? (object(selectedRow.amount).exponent as number)
            : null
        "
        @refresh="refresh"
        @saved="recordSaved"
        @access-denied="rejectAuthority"
      />
    </template>
  </UiPageShell>
</template>

<style scoped>
.finance-panel {
  background: var(--panel);
  border-radius: var(--radius);
  padding: var(--inset);
}
.finance-state:empty {
  display: none;
}
.finance-included {
  width: 100%;
  min-height: 54px;
  height: auto;
  padding-block: 10px;
  border-bottom: 1px solid var(--line);
  border-radius: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.finance-included :deep(.ui-button__label) {
  flex: 1;
  text-align: left;
}
@media (max-width: 440px) {
  .finance-tabs {
    width: 100%;
  }
  .finance-tabs :deep(.ui-tabs) {
    width: 100%;
  }
  .finance-tabs :deep([role='tab']) {
    padding-inline: 5px;
    min-width: 0;
    flex: 1 1 auto;
    font-size: 13px;
  }
  .finance-tabs :deep([role='tab'] span) {
    white-space: normal;
  }
}
</style>
