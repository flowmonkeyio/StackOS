<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { UiBadge, UiButton, UiDescriptionList, UiEmptyState, UiIcon, UiLoadingState, UiSelect, UiSidePanel } from '@/components/ui'
import ProviderMark from '@/components/domain/ProviderMark.vue'
import { formatUsd, formatPercent } from '@/lib/stackos/format'
import { resolveStatus } from '@/design/status'
import { useCostsStore, INTEGRATION_KINDS, type IntegrationKind, type IntegrationBudget } from '@/stores/costs'

const { cost, month, costLoading, budgets, budgetsLoaded, budgetsLoading, costError, budgetsError } = storeToRefs(useCostsStore())
const emit = defineEmits<{ retry: [] }>()
const filter = ref('')
const selected = ref('')
type IntegrationKindLabels = { [Key in IntegrationKind]: string }

const integrationLabels: IntegrationKindLabels = {
  dataforseo: 'DataForSEO',
  firecrawl: 'Firecrawl',
  'openai-images': 'OpenAI Images',
  reddit: 'Reddit',
  'google-paa': 'Google PAA',
  jina: 'Jina Reader',
  ahrefs: 'Ahrefs',
}

function integrationLabel(kind: string): string {
  return INTEGRATION_KINDS.includes(kind as IntegrationKind)
    ? integrationLabels[kind as IntegrationKind]
    : kind
}


function status(budget?: IntegrationBudget) {
  if (!budget) return budgetsLoaded.value
    ? { label: 'No cap', tone: 'neutral' as const }
    : { label: budgetsLoading.value ? 'Loading…' : 'Unavailable', tone: 'neutral' as const }
  if (budget.monthly_budget_usd === 0) return { label: 'Zero cap', tone: 'warning' as const }
  const pct = budget.current_month_spend / budget.monthly_budget_usd * 100
  return resolveStatus('budget', pct >= 100 ? 'overBudget' : pct >= budget.alert_threshold_pct ? 'approaching' : 'underBudget')
}
const rows = computed(() => {
  const costs = cost.value?.by_integration
  const caps = new Map(budgets.value.map(record => [record.kind, record]))
  const keys = new Set([...Object.keys(costs ?? {}), ...caps.keys()])
  return Array.from(keys, key => {
    const cap = caps.get(key)
    const percent = cap?.monthly_budget_usd ? cap.current_month_spend / cap.monthly_budget_usd * 100 : null
    return { key, name: integrationLabel(key), cap, percent, status: status(cap),
      spend: costs?.[key] == null ? '—' : formatUsd(costs[key]) }
  })
})
const options = computed(() => [
  { value: '', label: 'All budgets' },
  ...Array.from(new Set(rows.value.map(row => row.status.label)), label => ({ value: label, label })),
])
const visible = computed(() => rows.value.filter(row => !filter.value || row.status.label === filter.value))
const active = computed(() => visible.value.find(row => row.key === selected.value))
const details = computed(() => {
  const row = active.value
  if (!row) return []
  const cap = row.cap
  const values = [{ label: 'Current spend', value: row.spend }]
  if (!cap) return values
  const remaining = cap.monthly_budget_usd - cap.current_month_spend
  return [
    ...values,
    { label: 'Monthly cap', value: formatUsd(cap.monthly_budget_usd) },
    { label: 'Budget used', value: formatUsd(cap.current_month_spend) + (row.percent != null ? ' · ' + formatPercent(row.percent, 1) : '') },
    { label: remaining < 0 ? 'Over cap' : 'Remaining', value: formatUsd(Math.abs(remaining)) },
    { label: 'Alert threshold', value: formatPercent(cap.alert_threshold_pct) + ' · ' + formatUsd(cap.monthly_budget_usd * cap.alert_threshold_pct / 100) },
    { label: 'Tracked calls', value: cap.current_month_calls.toLocaleString() },
    { label: 'Request limit', value: cap.qps + ' queries per second' },
    ...(cap.last_reset ? [{ label: 'Last reset', value: cap.last_reset.slice(0, 10) }] : []),
  ]
})
onBeforeUpdate(() => {
  if (!budgetsLoaded.value || !options.value.some(option => option.value === filter.value)) filter.value = ''
  if (!active.value) selected.value = ''
})
</script>

<template>
  <section
    class="vendors"
    aria-label="Current month spend and budget caps"
  >
    <div class="vendor-head">
      <h2 class="t-h2">
        Current month spend
      </h2>
      <div
        v-if="budgetsLoaded && budgets.length"
        class="w-44 max-w-full"
      >
        <UiSelect
          v-model="filter"
          aria-label="Filter by budget status"
          :options="options"
        />
      </div>
    </div>
    <div class="vendor-state text-fg-muted">
      <span v-if="costError || budgetsError">{{ costError ? 'Spend' : 'Budget caps' }} could not refresh.</span>
      <span v-else-if="budgetsLoaded && !budgets.length">No budget caps. Limits appear here once configured.</span>
    </div>
    <div
      v-if="visible.length"
      class="vendor-table"
    >
      <table aria-label="Spend and budget caps by integration">
        <thead>
          <tr>
            <th
              scope="col"
              class="text-left"
            >
              Integration
            </th>
            <th scope="col">
              Spend (USD)
            </th>
            <th
              scope="col"
              class="detail"
            >
              Budget cap
            </th>
            <th
              scope="col"
              class="detail w-[19%] text-left"
            >
              Used
            </th>
            <th
              scope="col"
              class="detail"
            >
              Alert
            </th>
            <th
              scope="col"
              class="detail"
            >
              Calls
            </th>
            <th
              scope="col"
              class="detail"
            >
              <abbr title="Queries per second">QPS</abbr>
            </th>
            <th
              scope="col"
              class="detail text-left"
            >
              Status
            </th>
            <th
              scope="col"
              class="w-8"
            >
              <span class="sr-only">Details</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in visible"
            :key="row.key"
            @click="selected = row.key"
          >
            <td class="text-left">
              <button
                class="focus-ring vendor-link"
                aria-description="Inspect spend and budget"
                @click.stop="selected = row.key"
              >
                <ProviderMark
                  :name="row.name"
                  :provider-key="row.key"
                  size="xs"
                />
                <span class="min-w-0">{{ row.name }}</span>
              </button>
              <div class="summary">
                <UiBadge :tone="row.status.tone">
                  {{ row.status.label }}
                </UiBadge>
              </div>
            </td>
            <td class="font-medium">
              {{ row.spend }}<small
                v-if="row.cap"
                class="summary"
              >of {{ formatUsd(row.cap.monthly_budget_usd) }}</small>
            </td>
            <td class="detail">
              {{ row.cap ? formatUsd(row.cap.monthly_budget_usd) : '—' }}
            </td>
            <td class="detail text-left">
              <div
                v-if="row.cap && row.percent != null"
                class="meter"
              >
                <div
                  class="track"
                  aria-hidden="true"
                >
                  <span
                    :style="{ width: Math.min(100, row.percent) + '%' }"
                    :class="row.status.tone"
                  />
                  <i :style="{ left: row.cap.alert_threshold_pct + '%' }" />
                </div>
                {{ formatPercent(row.percent) }}
              </div>
              <span v-else>—</span>
            </td>
            <td class="detail">
              {{ row.cap ? formatPercent(row.cap.alert_threshold_pct) : '—' }}
            </td>
            <td class="detail">
              {{ row.cap?.current_month_calls.toLocaleString() ?? '—' }}
            </td>
            <td class="detail">
              {{ row.cap?.qps ?? '—' }}
            </td>
            <td class="detail text-left">
              <UiBadge
                dot
                :tone="row.status.tone"
              >
                {{ row.status.label }}
              </UiBadge>
            </td>
            <td class="text-fg-muted">
              <UiIcon name="chevron-right" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <UiLoadingState
      v-else-if="costLoading || budgetsLoading"
      label="Loading spend and budget caps…"
    />
    <UiEmptyState
      v-else-if="filter"
      title="No vendors match"
      description="Choose a different budget status."
      size="sm"
    >
      <template #actions>
        <UiButton @click="filter = ''">
          Clear filter
        </UiButton>
      </template>
    </UiEmptyState>
    <UiEmptyState
      v-else-if="!cost && !budgetsLoaded"
      title="Spend and budget caps unavailable"
      description="Refresh to reload these readings."
      size="sm"
    />
    <div class="vendor-note">
      <UiIcon name="shield-check" /> Run-plan guard checks configured limits before vendor calls.
    </div>
    <UiSidePanel
      :model-value="!!active"
      :title="active?.name"
      :description="month + ' · USD'"
      @close="selected = ''"
    >
      <div
        v-if="active"
        class="space-y-5"
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h3 class="t-h3">
            Budget cap
          </h3>
          <UiBadge
            :tone="active.status.tone"
            dot
          >
            {{ active.status.label }}
          </UiBadge>
        </div>
        <UiDescriptionList
          :items="details"
          numeric
          aria-label="Spend and budget details"
        />
        <p
          v-if="costError || budgetsError"
          role="status"
          class="text-warning-fg"
        >
          {{ costError ? 'Spend could not refresh.' : '' }} {{ budgetsError ? 'Budget limits and calls could not refresh.' : '' }}
        </p>
        <p class="text-fg-muted">
          {{ active.cap ? 'The run-plan guard checks this budget before vendor calls. Ask your agent to change the limit or pacing.' : budgetsLoaded ? 'No monthly cap is configured for this integration.' : 'Refresh budgets to check the limits for this integration.' }}
        </p>
      </div>
      <template #footer>
        <UiButton
          v-if="costError || budgetsError"
          :loading="costLoading || budgetsLoading"
          @click="emit('retry')"
        >
          Retry
        </UiButton>
        <UiButton @click="selected = ''">
          Close
        </UiButton>
      </template>
    </UiSidePanel>
  </section>
</template>

<style scoped>
.vendors { container-type: inline-size; grid-column: 1 / -1; min-width: 0; background: var(--panel); border-radius: var(--radius); padding: var(--inset); }
.vendor-head, .vendor-note, .vendor-link { display: flex; align-items: center; gap: 9px; }
.vendor-head { justify-content: space-between; min-height: 40px; flex-wrap: wrap; }
.vendor-head h2 { font-size: 19px; font-weight: 550; }
.vendor-state { font-size: 13px; min-height: 24px; }
.vendor-table { border: 1px solid var(--line); border-radius: 14px; overflow: hidden; }
table { width: 100%; font-variant-numeric: tabular-nums; text-align: right; overflow-wrap: anywhere; }
th { background: var(--soft); font-size: 13px; color: var(--muted); font-weight: 480; }
td, th { padding: 13px 10px; }
td:first-child, th:first-child { padding-left: var(--inset); width: 20%; }
tbody tr { border-top: 1px solid var(--line); cursor: pointer; }
tbody tr:hover { background: var(--hover); }
.vendor-link { font-weight: 550; text-align: left; border-radius: 6px; min-height: 34px; max-width: 100%; cursor: pointer; }
.meter { display: grid; grid-template-columns: minmax(36px, 1fr) auto; align-items: center; gap: 7px; }
.track { position: relative; height: 7px; border-radius: 5px; background: var(--line); }
.track span { display: block; height: 100%; border-radius: inherit; background: var(--teal); }
.track span.danger { background: var(--red); }
.track span.warning { background: var(--amber); }
.track i { position: absolute; width: 1px; top: -2px; height: 11px; background: var(--text); }
.vendor-note { margin-top: 15px; color: var(--muted); font-size: 13px; }
.summary { display: none; }
@container (max-width: 850px) {
  .detail { display: none; }
  td:first-child, th:first-child { width: 52%; }
  .summary { display: block; color: var(--muted); margin-top: 4px; }
}
@container (max-width: 390px) {
  td, th { padding: 11px 4px; }
  td:first-child, th:first-child { padding-left: 8px; }
  .vendor-link { font-size: 13px; gap: 5px; }
}
</style>
