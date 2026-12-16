<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SchemaFinanceProjectionOut } from '@/api'
import DataTable from '@/components/DataTable.vue'
import { UiBadge, UiButton, UiEmptyState, UiIcon, UiMetricCard, UiSelect } from '@/components/ui'
import { formatMoney, metricText, object, objects, refs, text } from '@/lib/finance'
import FinanceOverviewCharts from './FinanceOverviewCharts.vue'
import { contributionRows, overviewCurrencies } from './overviewViewModel'
import { financeRecordLabel, reportingReadiness } from './reportingReadiness'

const props = defineProps<{
  projection: SchemaFinanceProjectionOut
  disabled?: boolean
  reviewAllowed?: boolean
}>()
const emit = defineEmits<{
  inspect: [recordRefs: string[]]
  record: [recordRef: string]
  drill: [dimension: string, row: Record<string, unknown>]
  records: []
  review: []
}>()
const currencies = computed(() => overviewCurrencies(props.projection))
const readiness = computed(() => reportingReadiness(props.projection))
const selectedCurrency = ref('')
const selected = computed(
  () =>
    currencies.value.find((row) => row.currency === selectedCurrency.value) ?? currencies.value[0],
)
const currencyMetric = computed(() =>
  props.projection.metrics_by_currency.find((row) => row.currency === selected.value?.currency),
)
const metrics = computed(() => {
  const currency = currencyMetric.value
  if (!currency) return []
  const cards = [
    { key: 'revenue', label: 'Revenue', icon: 'trending-up' },
    { key: 'spend', label: 'Spend', icon: 'wallet' },
    { key: 'profit', label: 'Operating profit', icon: 'chart-bar' },
  ].map(({ key, label, icon }) => {
    const metric = object(currency[key])
    const records = refs(metric.included_record_refs)
    return {
      key,
      label,
      icon,
      records,
      value: metricText(metric),
      hint:
        metric.state === 'partial'
          ? 'Partial total'
          : metric.state === 'complete'
            ? records.length
              ? 'Inspect records'
              : undefined
            : 'Not available',
    }
  })
  const included = [...new Set(cards.flatMap((card) => card.records))]
  return [
    ...cards,
    {
      key: 'records',
      label: 'Included records',
      icon: 'copy',
      records: included,
      value: String(included.length),
      hint: included.length ? 'View records' : 'No linked records',
    },
  ]
})
const flags = computed(() => {
  const review = new Map<string, string>()
  for (const item of props.projection.review_items) {
    const id = text(item.record_ref)
    if (id) review.set(id, text(item.reason).replaceAll('_', ' ') || 'Check supporting sources')
  }
  for (const row of props.projection.rows) {
    const id = text(row.record_ref)
    if (id && row.needs_review && !review.has(id)) review.set(id, 'Check supporting sources')
  }
  for (const id of props.projection.undated_or_period_only) review.set(id, 'Date not recorded')
  return [...review].map(([id, reason]) => ({
    id,
    reason,
    label: financeRecordLabel(props.projection, id),
    amount: props.projection.rows.find((row) => row.record_ref === id)?.amount,
  }))
})
const dimension = ref('')
const groups = computed(() => [
  ...Object.entries(object(props.projection.breakdowns)).map(([key, value]) => ({
    key,
    label: 'By ' + key,
    rows: objects(value),
  })),
  { key: 'date', label: 'By date', rows: objects(props.projection.trend) },
])
const group = computed(
  () =>
    groups.value.find((item) => item.key === dimension.value) ??
    groups.value.find((item) => item.rows.length) ??
    groups.value[0]!,
)
const contributions = computed(() => contributionRows(group.value.rows, props.projection))
function drill(row: Record<string, unknown>) {
  if (props.disabled) return
  if (group.value.key === 'date') emit('inspect', refs(row.included_record_refs))
  else emit('drill', group.value.key, row)
}
</script>

<template>
  <section
    class="overview"
    aria-label="Finance overview"
  >
    <UiEmptyState
      v-if="!readiness.hasMetrics"
      class="overview-panel"
      icon="chart-bar"
      title="Totals are not available yet"
      :description="
        readiness.hasChartMetrics
          ? 'Only the prior period has supported totals. Review the comparison below.'
          : 'Check your expenses and income for missing dates or amounts. Existing records are still available to inspect.'
      "
    >
      <template #actions>
        <UiButton
          variant="primary"
          icon-right="arrow-right"
          @click="emit('records')"
        >
          View expenses &amp; income
        </UiButton>
      </template>
    </UiEmptyState>
    <div
      v-if="selected && readiness.hasChartMetrics"
      class="overview-grid"
    >
      <section
        v-if="readiness.hasMetrics"
        class="overview-panel totals"
      >
        <header>
          <h2>{{ selected.currency }} totals</h2>
          <UiSelect
            v-if="currencies.length > 1"
            size="sm"
            aria-label="Graph currency"
            :model-value="selected.currency"
            :options="currencies.map((row) => ({ value: row.currency, label: row.currency }))"
            @update:model-value="selectedCurrency = String($event)"
          />
        </header>
        <p class="overview-date">
          {{ selected.currentWindow }}
        </p>
        <div
          v-if="metrics.length"
          class="overview-metrics"
          :class="{ precise: metrics.some((row) => row.value.length > 17) }"
        >
          <div
            v-for="metric in metrics"
            :key="metric.key"
            class="metric"
            :class="{ highlighted: metric.key === 'revenue' && metric.value !== 'Unavailable' }"
          >
            <UiMetricCard
              :label="metric.label"
              :value="metric.value"
              :hint="metric.hint"
              :icon="metric.icon"
            />
            <button
              v-if="metric.records.length"
              type="button"
              class="focus-ring metric-open"
              :disabled="disabled"
              :aria-label="`${metric.label} · ${metric.value} · Inspect included records`"
              @click="emit('inspect', metric.records)"
            >
              <span class="sr-only">Inspect included records</span>
            </button>
          </div>
        </div>
        <p
          v-else
          class="text-fg-muted"
        >
          Only the prior period includes this currency.
        </p>
      </section>
      <FinanceOverviewCharts
        :currencies="currencies"
        :currency="readiness.hasMetrics ? selected.currency : undefined"
        :disabled="disabled"
        class="overview-panel"
        :class="{ 'col-span-full': !readiness.hasMetrics }"
        @inspect="emit('inspect', $event)"
      />
    </div>
    <div class="overview-grid lower">
      <section class="overview-panel review">
        <header>
          <h2>Needs review</h2>
          <UiBadge
            v-if="flags.length"
            tone="warning"
          >
            {{ flags.length }} {{ flags.length === 1 ? 'record' : 'records' }}
          </UiBadge>
        </header>
        <div v-if="flags.length">
          <button
            v-for="item in flags.slice(0, 3)"
            :key="item.id"
            class="flag focus-ring"
            :disabled="disabled"
            @click="emit('record', item.id)"
          >
            <span class="grow">{{ item.label }}<small>{{ item.reason }}</small></span>
            <span
              v-if="item.amount"
              class="tabular-nums"
            >{{ formatMoney(item.amount) }}</span>
            <UiIcon
              name="chevron-right"
              class="size-4 shrink-0"
            />
          </button>
        </div>
        <p
          v-else
          class="text-fg-muted"
        >
          No review flags for this selection.
        </p>
        <div class="flex flex-wrap justify-between gap-2">
          <UiButton
            v-if="flags.length"
            size="sm"
            variant="link"
            icon-right="arrow-right"
            :disabled="disabled"
            @click="
              emit(
                'inspect',
                flags.map((item) => item.id),
              )
            "
          >
            See flagged records
          </UiButton>
          <UiButton
            v-else
            size="sm"
            variant="link"
            icon-right="arrow-right"
            @click="emit('records')"
          >
            Expenses &amp; income
          </UiButton>
          <UiButton
            v-if="reviewAllowed"
            size="sm"
            @click="emit('review')"
          >
            Review history
          </UiButton>
        </div>
      </section>
      <section class="overview-panel breakdowns">
        <header>
          <h2>Detailed breakdowns</h2>
          <UiSelect
            :model-value="group.key"
            aria-label="Group contributions by"
            size="sm"
            :options="groups.map((row) => ({ value: row.key, label: row.label }))"
            @update:model-value="dimension = String($event)"
          />
        </header>
        <DataTable
          v-if="contributions.length"
          :key="group.key"
          :items="contributions"
          :columns="[
            group.key === 'date'
              ? { key: 'date', label: 'Date' }
              : { key: 'label', label: 'Group' },
            { key: 'currency', label: 'Currency' },
            { key: 'spend', label: 'Spend contribution' },
            { key: 'revenue', label: 'Revenue contribution' },
          ]"
          :interactive="!disabled"
          :aria-label="group.key === 'date' ? 'Finance trend' : group.key + ' breakdown'"
          max-height="340px"
          @row-click="drill"
        />
        <p
          v-else
          class="text-fg-muted"
        >
          There are no supported amounts to group.
        </p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.overview {
  container-type: inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space);
}
.overview-grid {
  display: grid;
  grid-template-columns: minmax(376px, 0.84fr) minmax(0, 1.16fr);
  gap: 18px;
}
.overview-panel {
  min-width: 0;
  padding: 20px;
  background: var(--panel);
  border-radius: var(--radius);
  overflow-wrap: anywhere;
}
.overview header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  min-height: 36px;
}
.overview header :deep(.ui-select) {
  width: auto;
  max-width: 100%;
}
.overview h2 {
  font-size: 19px;
  font-weight: 550;
  letter-spacing: -0.025em;
}
.overview-date {
  color: var(--muted);
  font-size: 13px;
  margin: 3px 0 16px;
}
.totals {
  display: flex;
  flex-direction: column;
}
.overview-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  flex: 1;
}
.metric {
  display: flex;
  position: relative;
  background: var(--soft);
  border-radius: 15px;
}
.metric:has(.metric-open:enabled:hover) {
  background: var(--hover);
}
.metric.highlighted {
  background: var(--accent);
  color: var(--on-button);
}
.metric.highlighted:has(.metric-open:enabled:hover) {
  background: color-mix(in srgb, var(--accent) 90%, var(--text));
}
.metric-open {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  cursor: pointer;
}
.metric-open:disabled,
.flag:disabled {
  cursor: default;
}
.metric :deep(.ui-metric-card) {
  display: grid;
  grid-template-rows: auto 1fr auto;
  align-items: end;
  background: transparent;
  min-height: 132px;
  padding: 16px;
  width: 100%;
}
.metric :deep(.ui-metric-card > p:first-of-type) {
  align-self: start;
  color: inherit;
  padding-right: 28px;
}
.metric :deep(.ui-metric-card > div > span) {
  font-size: 24px;
  letter-spacing: -0.03em;
  font-weight: 520;
  line-height: 1.2;
}
.metric :deep(.ui-metric-card > svg) {
  background: var(--line);
  color: inherit;
  border-radius: 50%;
  width: 28px;
  height: 28px;
  padding: 6px;
}
.highlighted :deep(.ui-metric-card > svg) {
  background: color-mix(in srgb, currentColor 15%, transparent);
}
.highlighted :deep(.ui-metric-card :is(p, span)) {
  color: inherit;
}
.lower {
  align-items: start;
}
.review,
.breakdowns {
  display: grid;
  gap: 14px;
  grid-template-columns: minmax(0, 1fr);
}
.breakdowns :deep(td) {
  font-variant-numeric: tabular-nums;
}
.flag {
  display: flex;
  width: 100%;
  min-height: 66px;
  align-items: center;
  gap: 12px;
  border-bottom: 1px solid var(--line);
  padding: 12px 0;
  font-weight: 460;
  text-align: left;
}
.flag:hover:enabled {
  background: var(--soft);
  cursor: pointer;
}
.flag small {
  display: block;
  color: var(--muted);
  font-size: 13px;
}
.flag .tabular-nums {
  max-width: 44%;
}
@container (max-width: 1070px) {
  .metric :deep(.ui-metric-card > div > span) {
    font-size: 21px;
  }
  .metric :deep(.ui-metric-card) {
    padding: 12px;
  }
  .overview-metrics {
    gap: 8px;
  }
  .overview-panel {
    padding: 16px;
  }
}
@container (max-width: 865px) {
  .overview-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .overview-metrics {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .metric :deep(.ui-metric-card > div > span) {
    font-size: 18px;
  }
}
@container (max-width: 650px) {
  .overview-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .overview-panel {
    padding: 14px;
  }
}
@container (max-width: 440px) {
  .metric :deep(.ui-metric-card > div > span) {
    font-size: 18px;
  }
  .metric :deep(.ui-metric-card > svg) {
    display: none;
  }
  .metric :deep(.ui-metric-card > p:first-of-type) {
    padding: 0;
    font-size: 13px;
  }
}
.overview-metrics.precise {
  grid-template-columns: minmax(0, 1fr);
}
.precise .metric :deep(.ui-metric-card) {
  min-height: 0;
  padding: 12px 14px;
}
.precise .metric :deep(.ui-metric-card > div > span) {
  font-size: 18px;
}
</style>
