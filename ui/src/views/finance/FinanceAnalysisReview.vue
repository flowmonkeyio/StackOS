<script setup lang="ts">
import type { SchemaFinanceContentOut } from '@/api'
import MarkdownView from '@/components/MarkdownView.vue'
import {
  UiButton,
  UiCallout,
  UiEmptyState,
  UiFormField,
  UiLoadingState,
  UiSelect,
  UiSidePanel,
} from '@/components/ui'
import { formatMoney, object, objects, refs, text } from '@/lib/finance'
import FinanceOverviewInsights from './FinanceOverviewInsights.vue'
import type { InsightsModel } from './insightsViewModel'

const visible = defineModel<boolean>({ required: true })
defineProps<{
  period: string
  privateSearch: boolean
  queueLoading: boolean
  queueError: string
  reviewError: string
  retryAllowed: boolean
  analysisKind: string
  selectedRequest: Record<string, unknown> | null
  requests: Record<string, unknown>[]
  statusText: string
  insights: InsightsModel
  analysis: SchemaFinanceContentOut | null
  reportAllowed: boolean
  loading: boolean
  analysisLoading: boolean
  pendingAnalysis: boolean
}>()
const emit = defineEmits<{
  'update:analysisKind': [kind: string]
  clearSearch: []
  reload: []
  request: []
  refresh: []
  inspectRequest: []
  selectRequest: [id: string]
  inspect: [recordRef: string]
}>()
</script>
<template>
  <UiSidePanel
    v-model="visible"
    title="Review finances"
    :description="period"
    size="lg"
  >
    <section
      class="space-y-4 [overflow-wrap:anywhere]"
      aria-label="Agent finance analysis"
    >
      <UiCallout
        v-if="reviewError"
        role="alert"
        variant="warning"
      >
        {{ reviewError }}
        <p v-if="analysis">
          Showing the last result for this request.
        </p>
      </UiCallout>
      <UiCallout
        v-if="pendingAnalysis"
        variant="warning"
      >
        <p role="status">
          {{ statusText }}
        </p>
        <div class="mt-2 flex flex-wrap gap-2">
          <UiButton
            size="sm"
            :disabled="!retryAllowed"
            @click="emit('request')"
          >
            Retry original request
          </UiButton>
          <UiButton
            size="sm"
            :disabled="loading"
            @click="emit('inspectRequest')"
          >
            Inspect Finance requests
          </UiButton>
        </div>
      </UiCallout>
      <UiCallout
        v-else-if="privateSearch"
        variant="warning"
      >
        Private search text cannot be included in a request.
        <UiButton
          variant="link"
          :disabled="loading"
          @click="emit('clearSearch')"
        >
          Clear search and apply
        </UiButton>
      </UiCallout>
      <p class="text-sm text-fg-muted">
        An authorized host must pick up the request. The agent reviews this selection and returns
        independently checked findings.
      </p>
      <div class="grid gap-3 justify-items-start pb-4 border-b border-subtle">
        <UiFormField
          class="w-full"
          label="Analysis question"
        >
          <UiSelect
            :model-value="analysisKind"
            :options="[
              { value: 'opportunities', label: 'Categories and concerns' },
              { value: 'spending', label: 'Spending review' },
              { value: 'collections', label: 'Collection timing' },
              { value: 'cashflow', label: 'Cashflow questions' },
              { value: 'review-records', label: 'Source quality' },
            ]"
            @update:model-value="emit('update:analysisKind', String($event))"
          />
        </UiFormField><UiButton
          variant="primary"
          :disabled="
            !reportAllowed || loading || analysisLoading || !!pendingAnalysis || privateSearch
          "
          @click="emit('request')"
        >
          {{ selectedRequest ? 'Request new review' : 'Request review' }}
        </UiButton>
      </div>
      <UiCallout
        v-if="queueError"
        variant="warning"
        role="alert"
      >
        {{ queueError }}
        <UiButton
          size="sm"
          :disabled="queueLoading || loading"
          @click="emit('reload')"
        >
          Refresh Finance requests
        </UiButton>
      </UiCallout>
      <UiLoadingState
        v-if="queueLoading"
        :inline="!!requests.length"
        label="Checking previous requests…"
        shape="detail"
      />
      <UiEmptyState
        v-if="!requests.length && !queueError && !queueLoading && !pendingAnalysis && !loading"
        icon="inbox"
        title="No review requested"
        description="Previous requests and their findings will appear here."
      />
      <UiFormField
        v-if="requests.length"
        label="Previous analysis requests"
      >
        <UiSelect
          :disabled="!reportAllowed || loading"
          placeholder="Choose a request"
          :model-value="String(selectedRequest?.id || '')"
          :options="
            requests.map((r) => ({
              value: String(r.id),
              label: `Request ${r.id} · ${text(r.status)}`,
            }))
          "
          @update:model-value="
            (value) => {
              emit('selectRequest', String(value))
            }
          "
        />
      </UiFormField><template v-if="selectedRequest">
        <h3
          class="t-h3"
          role="status"
        >
          {{ statusText }}
        </h3>
        <div class="flex flex-wrap gap-2">
          <UiButton
            data-test="inspect-finance-request"
            :data-request-id="selectedRequest.id"
            :disabled="!reportAllowed"
            @click="emit('inspectRequest')"
          >
            Inspect analysis request
          </UiButton><UiButton
            :loading="analysisLoading"
            :disabled="!reportAllowed"
            @click="emit('refresh')"
          >
            Refresh analysis status
          </UiButton>
        </div>
        <UiLoadingState
          v-if="analysisLoading"
          label="Checking review status…"
          :inline="!!analysis"
          shape="detail"
        />
        <p class="text-sm text-fg-muted">
          Original window:
          {{
            text(object(object(object(selectedRequest.metadata_json).metadata_json).query).start)
          }}
          through
          {{ text(object(object(object(selectedRequest.metadata_json).metadata_json).query).end) }}.
          Results retain the original request window and source. Selecting a finding does not adopt
          a financial decision.
        </p>
      </template><UiCallout
        v-if="analysis?.state === 'stale'"
        variant="warning"
      >
        Historical result: source changed after review. Request new analysis for current decisions.
      </UiCallout>
      <FinanceOverviewInsights
        v-if="insights.hasResult"
        :show-controls="false"
        :model="insights"
        :status="statusText"
        :has-request="!!selectedRequest"
        :request-allowed="reportAllowed && !loading && !analysisLoading && !pendingAnalysis"
        :refresh-allowed="reportAllowed && !!selectedRequest"
        :loading="analysisLoading"
        @request="emit('request')"
        @refresh="emit('refresh')"
        @inspect="emit('inspect', $event)"
      />
      <details
        v-if="
          analysis?.result || (analysis?.report && ['current', 'stale'].includes(analysis.state))
        "
        class="space-y-3"
      >
        <summary class="focus-ring cursor-pointer text-sm font-medium">
          Full analysis
        </summary>
        <div class="space-y-3 pt-2">
          <MarkdownView
            v-if="analysis?.report && ['current', 'stale'].includes(analysis.state)"
            :source="analysis.report"
          />
          <ul
            v-if="analysis?.result"
            class="space-y-3"
          >
            <li
              v-for="finding in objects(analysis.result.opportunities)"
              :key="text(finding.opportunity_ref)"
            >
              <p class="font-medium">
                {{ text(finding.kind).replaceAll('-', ' ') }}
              </p>
              <p>{{ text(finding.rationale) }}</p>
              <p class="text-sm text-fg-muted">
                Uncertainty: {{ text(finding.uncertainty) }}
              </p>
              <p v-if="finding.estimated_impact">
                Estimated impact: {{ formatMoney(finding.estimated_impact) }}
              </p>
              <UiButton
                v-for="evidence in refs(finding.evidence_refs)"
                :key="evidence"
                size="sm"
                variant="ghost"
                @click="emit('inspect', evidence)"
              >
                {{ evidence }}
              </UiButton>
            </li>
          </ul>
        </div>
      </details>
    </section>
    <template #footer>
      <UiButton @click="visible = false">
        Close
      </UiButton>
    </template>
  </UiSidePanel>
</template>
