import { computed, reactive, ref, type ComputedRef, type Ref } from 'vue'
import type {
  SchemaFinanceAccessOut,
  SchemaFinanceContentOut,
  SchemaFinanceProjectionOut,
  SchemaLocalAgentChatMessageOut,
} from '@/api'
import { callOperation } from '@/lib/operations'
import { newIntentId, object, snapshotRef, text } from '@/lib/finance'
import { insightsModel } from './insightsViewModel'
import { analysisStatusText, canonicalJson } from './financeViewHelpers'

type AnalysisSubmission = { payloadJson: string; inFlight: boolean }
// Keep only the safe queue payload in memory across project route remounts.
// An unknown submission must not become a new intent when the selection changes.
const analysisSubmissions = reactive(new Map<number, AnalysisSubmission>())

export interface UseFinanceAnalysisOptions {
  projectId: ComputedRef<number>
  access: Ref<SchemaFinanceAccessOut | null>
  projection: Ref<SchemaFinanceProjectionOut | null>
  loading: Ref<boolean>
  currentAuthority: ComputedRef<boolean>
  reportAllowed: ComputedRef<boolean>
  error: Ref<string>
  message: Ref<string>
  base: () => Record<string, unknown>
  isActive: () => boolean
  getRequestedAnalysisId: () => string
  onAnalysisSelected: (requestId: string) => Promise<void>
  rejectAuthority: (cause: unknown) => boolean
}

export function useFinanceAnalysis(options: UseFinanceAnalysisOptions) {
  const {
    projectId,
    access,
    projection,
    loading,
    currentAuthority,
    reportAllowed,
    error,
    message,
    base,
    isActive,
    getRequestedAnalysisId,
    onAnalysisSelected,
    rejectAuthority,
  } = options

  const requests = ref<Record<string, unknown>[]>([])
  const selectedRequest = ref<Record<string, unknown> | null>(null)
  const requestOpen = ref(false)
  const analysis = ref<SchemaFinanceContentOut | null>(null)
  const analysisLoading = ref(false)
  const analysisKind = ref('opportunities')
  let analysisSequence = 0

  const insights = computed(() => insightsModel(analysis.value, projection.value))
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
  const statusText = computed(() =>
    analysisStatusText(pendingAnalysis.value, analysis.value, selectedRequest.value),
  )

  function clearAnalysisContent() {
    requests.value = []
    selectedRequest.value = null
    requestOpen.value = false
    analysis.value = null
    analysisLoading.value = false
  }

  function cancelAnalysis() {
    analysisSequence++
    analysisLoading.value = false
  }

  async function loadRequests() {
    if (!access.value || !currentAuthority.value) return
    const sequence = analysisSequence,
      identity = JSON.stringify(base())
    try {
      const page = await callOperation<{ items: Record<string, unknown>[] }>('agentRequest.list', {
        project_id: projectId.value,
        claimable: false,
        limit: 100,
        response_mode: 'raw',
      })
      if (!isActive() || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
      const pending = analysisSubmissions.get(projectId.value)
      const payload = pending ? JSON.parse(pending.payloadJson) : null
      const verified = payload
        ? page.items.find(
            (row) =>
              row.request_key === `local-agent-chat:${payload.thread_key}:${payload.message_key}` &&
              canonicalJson(object(row.metadata_json).metadata_json) ===
                canonicalJson(payload.metadata_json),
          )
        : undefined
      if (verified) {
        analysisSubmissions.delete(projectId.value)
        message.value = `Original analysis request ${verified.id} verified in Finance. It retains its original project, window and source.`
      }
      requests.value = page.items.filter(
        (row) =>
          object(object(row.metadata_json).metadata_json).workspace_ref ===
          access.value?.workspace_ref,
      )
      const requestedId = getRequestedAnalysisId()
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
        if (!isActive() || sequence !== analysisSequence || identity !== JSON.stringify(base()))
          return
        if (
          String(requested.id) === requestedId &&
          object(object(requested.metadata_json).metadata_json).workspace_ref ===
            access.value?.workspace_ref
        )
          requests.value.push(requested)
      }
      const requested =
        (verified && requests.value.find((row) => row.id === verified.id)) ||
        requests.value.find((row) => String(row.id) === requestedId)
      if (requested) {
        selectedRequest.value = requested
        void refreshAnalysis()
      }
    } catch (cause) {
      if (isActive() && sequence === analysisSequence && identity === JSON.stringify(base())) {
        if (rejectAuthority(cause)) return
        message.value =
          'Agent queue unavailable. Retry Refresh in Finance to inspect the original request.'
      }
    }
  }

  function selectRequest(id: string) {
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
      if (!isActive() || id !== projectId.value) return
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
      await onAnalysisSelected(String(request.id))
    } catch {
      if (isActive() && id === projectId.value && analysisSubmissions.get(id) === submission)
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
    error.value = ''
    const id = selectedRequest.value.id
    try {
      const request = await callOperation<Record<string, unknown>>('agentRequest.get', {
        project_id: projectId.value,
        request_id: id,
        response_mode: 'raw',
      })
      if (!isActive() || sequence !== analysisSequence || identity !== JSON.stringify(base())) return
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
      if (isActive() && sequence === analysisSequence && identity === JSON.stringify(base()))
        analysis.value = value
    } catch (cause) {
      if (isActive() && sequence === analysisSequence && identity === JSON.stringify(base())) {
        if (rejectAuthority(cause)) return
        error.value =
          'Analysis result unavailable, mismatched or unsupported. Inspect its original request and current project Finance data.'
      }
    } finally {
      if (isActive() && sequence === analysisSequence) analysisLoading.value = false
    }
  }

  return {
    requests,
    selectedRequest,
    requestOpen,
    analysis,
    analysisLoading,
    analysisKind,
    insights,
    pendingAnalysis,
    pendingMetadata,
    retryAllowed,
    statusText,
    clearAnalysisContent,
    cancelAnalysis,
    loadRequests,
    selectRequest,
    requestAnalysis,
    refreshAnalysis,
  }
}
