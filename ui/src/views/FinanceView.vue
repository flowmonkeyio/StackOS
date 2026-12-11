<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type {
  SchemaFinanceAccessOut,
  SchemaFinanceProjectionOut,
  SchemaFinanceStatusOut,
  SchemaWriteEnvelopeProjectPluginOut,
} from '@/api'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import FinanceFilters from '@/components/finance/FinanceFilters.vue'
import FinanceRecordPanel from '@/components/finance/FinanceRecordPanel.vue'
import FinanceOverview from './finance/FinanceOverview.vue'
import FinanceRecordsSection from './finance/FinanceRecordsSection.vue'
import FinanceReports from './finance/FinanceReports.vue'
import FinanceAnalysisReview from './finance/FinanceAnalysisReview.vue'
import FinanceRequestDialog from './finance/FinanceRequestDialog.vue'
import {
  accessIdentityChanged,
  approvedReportingDefaultQuery,
  buildFinanceQueryArgs,
  canonicalJson,
  financeStatusMessage,
  initialFinanceQuery,
  isFinanceAuthorityRejection,
  isValidStatusForProject,
} from './finance/financeViewHelpers'
import { useFinanceAnalysis } from './finance/useFinanceAnalysis'
import { useFinanceReport } from './finance/useFinanceReport'
import { UiButton, UiCallout, UiEmptyState, UiPageShell, UiSkeleton } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { callOperation } from '@/lib/operations'
import { ApiError } from '@/lib/client'
import { useAuthStore } from '@/stores/auth'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { object, refs, text, type FinanceQuery } from '@/lib/finance'

const route = useRoute(),
  router = useRouter()
const { projectId } = useProjectRouteScope(route)
const auth = useAuthStore()
const catalog = useStackOsCatalogStore()
const pluginDisabled = ref(false),
  serverUnsupported = ref(false),
  enabling = ref(false)
const section = ref('overview'),
  loading = ref(false),
  error = ref(''),
  message = ref('')
const access = ref<SchemaFinanceAccessOut | null>(null)
// Retained access identifies the presentation only. New calls need current validation.
const authorityReady = ref(false)
const projection = ref<SchemaFinanceProjectionOut | null>(null)
const query = ref<FinanceQuery>(initialFinanceQuery())
const panelOpen = ref(false),
  recordRef = ref<string | null>(null),
  selectedRow = ref<Record<string, unknown>>({}),
  includedRefs = ref<string[]>([])
let active = true,
  basisInitialized = false,
  scopeSequence = 0,
  querySequence = 0

const base = () => ({
  project_id: projectId.value,
  workspace_ref: access.value?.workspace_ref,
  access_generation: access.value?.generation,
})
const currentAuthority = computed(() => authorityReady.value && !loading.value)
const reportAllowed = computed(
  () => currentAuthority.value && access.value?.modes.includes('export') === true,
)

const {
  report,
  reportURL,
  reportText,
  reportLoading,
  reportError,
  releaseReport,
  cancelReport,
  loadReport,
} = useFinanceReport({
  access,
  projection,
  reportAllowed,
  base,
  isActive: () => active,
  rejectAuthority,
})

const {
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
} = useFinanceAnalysis({
  projectId,
  access,
  projection,
  loading,
  currentAuthority,
  reportAllowed,
  error,
  message,
  base,
  isActive: () => active,
  getRequestedAnalysisId: () => text(route.query.analysis),
  onAnalysisSelected: async (requestId) => {
    await router.replace({ query: { ...route.query, analysis: requestId } })
  },
  rejectAuthority,
})

function clearContent() {
  releaseReport()
  projection.value = null
  clearAnalysisContent()
  panelOpen.value = false
  recordRef.value = null
  selectedRow.value = {}
  includedRefs.value = []
}

function clearScope() {
  scopeSequence++
  querySequence++
  cancelAnalysis()
  clearContent()
  access.value = null
  authorityReady.value = false
  error.value = ''
  message.value = ''
  loading.value = false
  pluginDisabled.value = false
  serverUnsupported.value = false
  enabling.value = false
}

function rejectAuthority(cause: unknown): boolean {
  if (!isFinanceAuthorityRejection(cause)) return false
  clearScope()
  error.value = 'Project Finance data access or source could not be verified. Refresh to retry.'
  return true
}

function isServerMode(): boolean {
  return auth.mode === 'server'
}

async function loadStatus() {
  if (loading.value) return
  if (auth.mode === 'server') {
    clearScope()
    serverUnsupported.value = true
    return
  }
  const sequence = ++scopeSequence,
    id = projectId.value
  querySequence++
  cancelAnalysis()
  cancelReport()
  loading.value = true
  error.value = ''
  authorityReady.value = false
  pluginDisabled.value = false
  serverUnsupported.value = false
  try {
    const response = await callOperation<{ data: SchemaFinanceStatusOut }>('finance.status', {
      project_id: id,
      response_mode: 'compact',
    })
    if (!active || sequence !== scopeSequence || id !== projectId.value) return
    if (!isValidStatusForProject(response.data, id)) {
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
    if (accessIdentityChanged(access.value, chosen as SchemaFinanceAccessOut)) clearContent()
    access.value = chosen as SchemaFinanceAccessOut
    authorityReady.value = true
    await loadQuery(query.value, !basisInitialized)
    if (active && sequence === scopeSequence) await loadRequests()
  } catch (cause) {
    if (active && sequence === scopeSequence) {
      const code = cause instanceof ApiError ? text(object(cause.data).finance_code) : ''
      const unsupportedOnServer =
        isServerMode() && cause instanceof ApiError && cause.status === 403 && !code
      if (code || (cause instanceof ApiError && [401, 403, 404].includes(cause.status)))
        clearScope()
      authorityReady.value = false
      serverUnsupported.value = unsupportedOnServer
      pluginDisabled.value = !unsupportedOnServer && code === 'plugin_not_enabled'
      error.value =
        unsupportedOnServer || pluginDisabled.value ? '' : financeStatusMessage(code)
    }
  } finally {
    if (active && sequence === scopeSequence) loading.value = false
  }
}

async function enableFinance() {
  if (!pluginDisabled.value || enabling.value || loading.value) return
  const id = projectId.value,
    sequence = scopeSequence
  enabling.value = true
  error.value = ''
  try {
    await callOperation<SchemaWriteEnvelopeProjectPluginOut>('plugin.enable', { project_id: id, plugin_slug: 'finance' })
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
    cancelAnalysis()
  }
  query.value = { ...value }
  loading.value = true
  error.value = ''
  cancelReport()
  const argumentsJson = buildFinanceQueryArgs(value, base())
  try {
    const response = await callOperation<{ data: SchemaFinanceProjectionOut }>(
      'finance.query',
      argumentsJson,
    )
    if (!active || sequence !== querySequence || identity !== JSON.stringify(base())) return
    if (applyApprovedDefault) {
      basisInitialized = true
      const defaulted = approvedReportingDefaultQuery(value, response.data.reporting_defaults)
      if (defaulted) {
        await loadQuery(defaulted)
        return
      }
    }
    if (projection.value && projection.value.snapshot.sha256 !== response.data.snapshot.sha256) {
      releaseReport()
      analysis.value = null
    }
    projection.value = response.data
  } catch (cause) {
    if (active && sequence === querySequence && identity === JSON.stringify(base())) {
      if (rejectAuthority(cause)) return
      error.value =
        cause instanceof ApiError && [400, 422].includes(cause.status)
          ? 'Check your filters and apply them again. Use a three-letter currency code, such as USD.'
          : 'Could not load this selection. Try again or adjust your filters.'
    }
  } finally {
    if (active && sequence === querySequence) loading.value = false
  }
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

function recordSaved() {
  message.value = 'Correction saved and read back. Refreshing current source.'
  void refresh()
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

onBeforeUnmount(() => {
  active = false
  clearScope()
})
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      :project-id="projectId"
      title="Finance"
      description="Expenses, income and documents stored with this project."
    >
      <template #actions>
        <UiButton
          data-test="refresh-finance"
          variant="ghost"
          :loading="loading"
          :disabled="enabling || loading"
          @click="refresh"
        >
          Refresh
        </UiButton>
      </template>
    </ProjectPageHeader>
    <UiCallout
      v-if="error"
      tone="danger"
      role="alert"
    >
      {{ error }}
    </UiCallout>
    <UiCallout
      v-if="serverUnsupported"
      data-test="finance-server-unsupported"
      tone="info"
    >
      Finance server operations are not yet enabled in this server environment.
    </UiCallout>
    <UiEmptyState
      v-if="pluginDisabled"
      data-test="finance-setup"
      icon="database"
      title="Set up Finance"
      description="Track expenses and income, keep supporting documents, and review reports. Enabling Finance prepares private local storage for this project and preserves existing records."
    >
      <template #actions>
        <UiButton
          data-test="enable-finance"
          variant="primary"
          :loading="enabling"
          :disabled="loading"
          @click="enableFinance"
        >
          Enable Finance
        </UiButton>
      </template>
    </UiEmptyState>
    <p
      v-if="projection && !currentAuthority"
      role="status"
      :class="loading ? 'sr-only' : 'text-sm text-fg-muted'"
    >
      {{
        loading
          ? 'Refreshing this selection…'
          : 'Showing the last loaded selection. Refresh to enable actions.'
      }}
    </p>
    <p
      v-if="message"
      role="status"
      class="text-sm text-fg-muted"
    >
      {{ message }}
    </p>
    <section
      v-if="loading && !access"
      class="min-h-[440px] space-y-5"
      aria-label="Loading Finance"
      aria-busy="true"
    >
      <UiSkeleton
        width="300px"
        height="36px"
      />
      <UiSkeleton
        shape="block"
        height="48px"
      />
      <UiSkeleton
        shape="block"
        height="280px"
      />
    </section>
    <FinanceRequestDialog
      v-if="access && currentAuthority && requestOpen"
      :key="`${projectId}:${selectedRequest?.id ?? 'queue'}`"
      :project-id="projectId"
      :workspace-ref="access.workspace_ref"
      :request-id="selectedRequest ? Number(selectedRequest.id) : null"
      :requests="requests"
      @close="requestOpen = false"
      @refresh="loadRequests"
    />
    <UiCallout
      v-if="pendingAnalysis"
      tone="warning"
      role="status"
    >
      <p>
        {{ pendingAnalysis.inFlight ? 'Submitting' : 'Unverified submission for' }}
        your review for
        {{ text(object(pendingMetadata.query).start) }} through
        {{ text(object(pendingMetadata.query).end) }}. Retry checks the original request before
        creating another review.
      </p>
      <UiButton
        :disabled="pendingAnalysis.inFlight || !retryAllowed"
        @click="requestAnalysis"
      >
        Retry original analysis request
      </UiButton>
      <UiButton @click="requestOpen = true">
        Inspect Finance requests
      </UiButton>
      <p
        v-if="!retryAllowed"
        class="text-sm"
      >
        The original project data identity has changed. Refresh to reconcile its persisted request
        in Finance before retrying.
      </p>
    </UiCallout>
    <template v-if="access">
      <TabBar
        :tabs="[
          { key: 'overview', label: 'Overview' },
          { key: 'records', label: 'Expenses & income' },
          { key: 'reports', label: 'Reports' },
        ]"
        :active-key="section"
        aria-label="Finance views"
        @change="section = $event"
      />
      <FinanceFilters
        :query="query"
        :disabled="!authorityReady || loading"
        :show-search="section === 'records'"
        :filter-options="projection?.filter_options"
        @apply="loadQuery"
      />
      <main
        class="min-h-[440px] min-w-0 space-y-5"
        aria-label="Finance selected view"
        :aria-busy="loading"
      >
        <section
          v-if="!projection"
          class="min-h-[440px] space-y-5"
          data-test="finance-pending"
        >
          <template v-if="loading">
            <p
              role="status"
              class="text-sm text-fg-muted"
            >
              Loading this selection…
            </p>
            <div
              v-if="section === 'overview'"
              class="grid grid-cols-1 gap-3 sm:grid-cols-3"
            >
              <UiSkeleton
                v-for="n in 3"
                :key="n"
                shape="block"
                height="108px"
              />
            </div>
            <UiSkeleton
              shape="block"
              :height="section === 'overview' ? '264px' : '360px'"
            />
          </template>
          <UiEmptyState
            v-else
            icon="search"
            title="Selection unavailable"
            description="Adjust your filters or refresh to try this selection again."
          />
        </section>
        <template v-if="projection">
          <UiCallout
            v-if="
              section === 'overview' &&
                query.recognition_basis === 'accrual' &&
                query.date_basis === 'issue' &&
                projection.coverage.state !== 'complete'
            "
            tone="warning"
          >
            Invoice amounts are incomplete. Check missing invoice dates in Expenses &amp;
            income.
          </UiCallout>
          <FinanceOverview
            v-if="section === 'overview'"
            :projection="projection"
            @inspect="includedRefs = $event"
            @drill="drill"
            @records="section = 'records'"
          />
          <FinanceRecordsSection
            :active="section === 'records'"
            :projection="projection"
            :query="query"
            :included-refs="includedRefs"
            :record-ref="recordRef"
            :current-authority="currentAuthority"
            :can-correct="access.modes.includes('correct')"
            @inspect="inspect"
            @create="createEntry"
            @query-change="loadQuery"
          />
          <FinanceReports
            v-if="section === 'reports'"
            :report="report"
            :report-url="reportURL"
            :report-text="reportText"
            :report-error="reportError"
            :report-loading="reportLoading"
            :report-allowed="reportAllowed"
            @render="loadReport"
          />
          <FinanceAnalysisReview
            v-if="section === 'overview'"
            v-model:analysis-kind="analysisKind"
            :selected-request="selectedRequest"
            :requests="requests"
            :status-text="statusText"
            :insights="insights"
            :analysis="analysis"
            :report-allowed="reportAllowed"
            :loading="loading"
            :analysis-loading="analysisLoading"
            :pending-analysis="!!pendingAnalysis"
            @request="requestAnalysis"
            @refresh="refreshAnalysis"
            @inspect-request="requestOpen = true"
            @select-request="selectRequest"
            @inspect="inspect($event)"
          />
        </template>
      </main>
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
