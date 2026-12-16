<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'
import { BarController, BarElement, CategoryScale, Chart, LinearScale, Tooltip } from 'chart.js'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn } from '@/components/types'
import { UiButton, UiSelect } from '@/components/ui'
import TabBar from '@/components/TabBar.vue'
import { formatMoney } from '@/lib/finance'
import { drawingScale, type OverviewCurrency, type TotalRow } from './overviewViewModel'

Chart.register(BarController, BarElement, CategoryScale, LinearScale, Tooltip)
const props = defineProps<{
  currencies: OverviewCurrency[]
  currency?: string
  disabled?: boolean
}>()
const emit = defineEmits<{ inspect: [recordRefs: string[]] }>()
const chosenCurrency = ref('')
const dayLabel = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
})
const mode = ref('trend')
const selected = computed(
  () =>
    props.currencies.find((row) => row.currency === (props.currency || chosenCurrency.value)) ||
    props.currencies[0],
)
const totalsCanvas = ref<HTMLCanvasElement | null>(null),
  trendCanvas = ref<HTMLCanvasElement | null>(null)
let totalsChart: Chart<'bar'> | null = null,
  trendChart: Chart<'bar'> | null = null
let observer: MutationObserver | null = null,
  signature = '',
  active = true
const totalScale = computed(() =>
  drawingScale(selected.value?.totals.flatMap((row) => [row.current, row.prior]) ?? []),
)
const trendScale = computed(() =>
  drawingScale(selected.value?.trend.flatMap((row) => [row.income, row.expenses]) ?? []),
)
const hasTotals = computed(() => selected.value?.totals.some((row) => row.current || row.prior))
const hasTrend = computed(() => selected.value?.trend.some((row) => row.income || row.expenses))
const showTrend = computed(() => hasTrend.value && (mode.value === 'trend' || !hasTotals.value))
const totalColumns = computed<DataTableColumn<TotalRow>[]>(() => {
  const columns: DataTableColumn<TotalRow>[] = [
    { key: 'label', label: 'Metric' },
    { key: 'currentText', label: 'Current' },
    { key: 'currentState', label: 'Current status', format: stateLabel },
  ]
  if (selected.value?.compared)
    columns.push(
      { key: 'priorText', label: 'Prior' },
      { key: 'priorState', label: 'Prior status', format: stateLabel },
      { key: 'changeText', label: 'Change' },
    )
  return columns
})
function stateLabel(value: unknown): string {
  return value === 'complete' ? 'Complete' : value === 'partial' ? 'Partial total' : 'Not available'
}
function chartStripe(fill: string, stripe: string) {
  if (typeof OffscreenCanvas === 'undefined') return fill
  const canvas = new OffscreenCanvas(8, 8)
  const context = canvas.getContext('2d')
  if (!context) return fill
  context.fillStyle = fill
  context.fillRect(0, 0, 8, 8)
  context.strokeStyle = stripe
  context.globalAlpha = 0.35
  context.lineWidth = 2
  for (const x of [-8, 0, 8]) {
    context.moveTo(x, 8)
    context.lineTo(x + 8, 0)
  }
  context.stroke()
  return context.createPattern(canvas, 'repeat') ?? fill
}
function paint() {
  if (!active) return
  if (!selected.value) {
    totalsChart?.destroy()
    totalsChart = null
    trendChart?.destroy()
    trendChart = null
    signature = ''
    return
  }
  const next = JSON.stringify([selected.value, document.documentElement.dataset.theme])
  if (signature === next) return
  signature = next
  const group = selected.value
  const style = getComputedStyle(
    totalsCanvas.value || trendCanvas.value || document.documentElement,
  )
  const token = (key: string) => style.getPropertyValue(`--color-${key}`).trim()
  const incomeColor = style.getPropertyValue('--orange').trim()
  const expenseColor = style.getPropertyValue('--chart-ink').trim()
  const patterned = chartStripe(incomeColor, style.getPropertyValue('--on-orange').trim())
  const totalColors = group.totals.map((row) => (row.id === 'revenue' ? incomeColor : expenseColor))
  const axes = {
    x: {
      ticks: {
        color: token('fg-muted'),
        font: { family: style.fontFamily },
        maxTicksLimit: 5,
        maxRotation: 0,
      },
      grid: { display: false },
    },
    y: {
      beginAtZero: true,
      ticks: { color: token('fg-muted'), font: { family: style.fontFamily } },
      grid: { color: token('border-subtle') },
    },
  }
  if (totalsCanvas.value) {
    const datasets = [
      {
        label: `Current · ${group.currentWindow}`,
        data: group.totals.map((row) => totalScale.value.value(row.current)),
        backgroundColor: [patterned, expenseColor],
        borderRadius: 6,
        borderColor: totalColors,
        borderWidth: 1,
      },
      ...(group.compared
        ? [
            {
              label: `Prior · ${group.priorWindow}`,
              data: group.totals.map((row) => totalScale.value.value(row.prior)),
              backgroundColor: style.getPropertyValue('--soft').trim(),
              borderRadius: 6,
              borderColor: totalColors,
              borderWidth: 2,
            },
          ]
        : []),
    ]
    const data = { labels: group.totals.map((row) => row.label), datasets }
    const options = {
      onClick: (_event: unknown, hits: { index: number; datasetIndex: number }[]) => {
        const hit = hits[0]
        if (!hit || props.disabled) return
        const row = group.totals[hit.index]
        const records = hit.datasetIndex === 0 ? row?.currentRefs : row?.priorRefs
        if (records?.length) emit('inspect', records)
      },
      responsive: true,
      maintainAspectRatio: false,
      animation: false as const,
      scales: axes,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (item: { dataIndex: number; datasetIndex: number }) => {
              const row = group.totals[item.dataIndex]
              return `${item.datasetIndex === 0 ? 'Current' : 'Prior'} ${row?.label}: ${item.datasetIndex === 0 ? row?.currentText : row?.priorText}`
            },
          },
        },
      },
    }
    if (totalsChart) {
      totalsChart.data = data
      totalsChart.options = options
      totalsChart.update('none')
    } else totalsChart = new Chart(totalsCanvas.value, { type: 'bar', data, options })
  } else {
    totalsChart?.destroy()
    totalsChart = null
  }
  if (trendCanvas.value) {
    const data = {
      labels: group.trendPoints.map((row) => row?.date ?? ''),
      datasets: [
        {
          label: 'Income contribution',
          data: group.trendPoints.map((row) => trendScale.value.value(row?.income ?? null)),
          borderColor: incomeColor,
          backgroundColor: patterned,
          borderRadius: 5,
          spanGaps: false,
        },
        {
          label: 'Expense contribution',
          data: group.trendPoints.map((row) => trendScale.value.value(row?.expenses ?? null)),
          borderColor: expenseColor,
          backgroundColor: expenseColor,
          borderRadius: 5,
          spanGaps: false,
        },
      ],
    }
    const options = {
      onClick: (_event: unknown, hits: { index: number }[]) => {
        const records = hits[0] && group.trendPoints[hits[0].index]?.includedRefs
        if (!props.disabled && records?.length) emit('inspect', records)
      },
      responsive: true,
      maintainAspectRatio: false,
      animation: false as const,
      scales: {
        ...axes,
        x: {
          ...axes.x,
          ticks: {
            ...axes.x.ticks,
            callback: (value: string | number) => {
              const date = group.trendPoints[Number(value)]?.date
              if (!date) return ''
              const instant = new Date(date + 'T00:00:00Z')
              return Number.isFinite(instant.getTime()) ? dayLabel.format(instant) : date
            },
          },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (item: { dataIndex: number; datasetIndex: number }) => {
              const row = group.trendPoints[item.dataIndex]
              return `${item.datasetIndex === 0 ? 'Income' : 'Expenses'}: ${formatMoney(item.datasetIndex === 0 ? row?.income : row?.expenses)}`
            },
          },
        },
      },
    }
    if (trendChart) {
      trendChart.data = data
      trendChart.options = options
      trendChart.update('none')
    } else trendChart = new Chart(trendCanvas.value, { type: 'bar', data, options })
  } else {
    trendChart?.destroy()
    trendChart = null
  }
}
onMounted(() => {
  paint()
  observer = new MutationObserver(() => {
    signature = ''
    paint()
  })
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
})
onUpdated(paint)
onBeforeUnmount(() => {
  active = false
  observer?.disconnect()
  totalsChart?.destroy()
  trendChart?.destroy()
})
</script>

<template>
  <section
    v-if="selected"
    class="finance-graphs"
    aria-label="Overview finance graphs"
  >
    <div class="flex flex-wrap items-center justify-between gap-2 min-h-9">
      <h2>Income versus expenses · {{ selected.currency }}</h2>
      <UiSelect
        v-if="!currency && currencies.length > 1"
        aria-label="Graph currency"
        size="sm"
        :model-value="selected.currency"
        :options="currencies.map((row) => ({ value: row.currency, label: row.currency }))"
        @update:model-value="chosenCurrency = String($event)"
      />
      <TabBar
        v-if="hasTrend && hasTotals"
        :tabs="[
          { key: 'trend', label: 'Trend' },
          { key: 'totals', label: selected.compared ? 'Compare' : 'Totals' },
        ]"
        :active-key="mode"
        aria-label="Finance graph"
        @change="mode = $event"
      />
    </div>
    <p class="plot-caption">
      Current: {{ selected.currentWindow }}
      <template v-if="selected.compared">
        · Prior: {{ selected.priorWindow }}
        <template v-if="selected.clamped">
          · Previous-year date was clamped to the supported calendar day.
        </template>
      </template>
    </p>
    <div
      v-if="hasTrend || hasTotals"
      class="plot"
    >
      <div class="plot-legend">
        <strong>{{
          showTrend ? 'Contributions' : selected.compared ? 'Period comparison' : 'Totals'
        }}</strong>
        <span><i />Income</span><span><i />Expenses</span>
      </div>
      <p
        v-if="selected.compared && !showTrend"
        class="text-sm text-fg-muted"
      >
        Current: solid bars · Prior: outlined bars
      </p>
      <div
        v-if="hasTotals"
        v-show="!showTrend"
        class="chart-frame"
      >
        <canvas
          ref="totalsCanvas"
          role="img"
          :aria-label="`Income versus expenses in ${selected.currency}, current ${selected.currentWindow}${selected.compared ? ', prior ' + selected.priorWindow : ''}. Exact values and changes in the table below.`"
        />
      </div>
      <div
        v-if="hasTrend"
        v-show="showTrend"
        class="chart-frame"
      >
        <canvas
          ref="trendCanvas"
          role="img"
          :aria-label="`Current income and expense contributions in ${selected.currency}, ${selected.currentWindow}. Missing dates are gaps. Exact daily values in the table below.`"
        />
      </div>
      <p class="text-xs text-fg-muted">
        {{ showTrend ? trendScale.description : totalScale.description }}
        <template v-if="showTrend">
          Missing dates appear as gaps.
        </template>
      </p>
    </div>
    <p
      v-if="!hasTrend"
      class="text-sm text-fg-muted"
    >
      No supported dated contributions can be plotted in this currency and window.
    </p>
    <p
      v-if="
        selected.coverage !== 'complete' ||
          selected.exactTotals.some(
            (row) =>
              row.currentState !== 'complete' || (selected.compared && row.priorState !== 'complete'),
          )
      "
      class="text-sm text-fg-muted"
    >
      Some totals are incomplete. Unavailable income is not zero.
    </p>
    <p
      v-if="totalScale.belowScaleCount"
      role="status"
      class="text-sm text-fg-muted"
    >
      {{ totalScale.belowScaleCount }} nonzero amount(s) are below drawing precision. Inspect their
      exact values in the table.
    </p>
    <p
      v-if="trendScale.belowScaleCount"
      role="status"
      class="text-sm text-fg-muted"
    >
      {{ trendScale.belowScaleCount }} nonzero contribution(s) are below drawing precision. Inspect
      their exact values below.
    </p>
    <details
      :open="selected.compared && !showTrend"
      class="space-y-3"
    >
      <summary class="focus-ring cursor-pointer py-1 text-sm font-medium">
        Exact values and included records
      </summary>
      <DataTable
        :items="selected.exactTotals"
        :columns="totalColumns"
        aria-label="Exact income and expense totals"
      />
      <div class="flex flex-wrap gap-2">
        <template
          v-for="row in selected.exactTotals"
          :key="row.id"
        >
          <UiButton
            v-if="row.currentRefs.length"
            :disabled="disabled"
            size="sm"
            variant="ghost"
            @click="emit('inspect', row.currentRefs)"
          >
            Inspect current {{ row.label.toLowerCase() }} records
          </UiButton>
          <UiButton
            v-if="selected.compared && row.priorRefs.length"
            :disabled="disabled"
            size="sm"
            variant="ghost"
            @click="emit('inspect', row.priorRefs)"
          >
            Inspect prior {{ row.label.toLowerCase() }} records
          </UiButton>
        </template>
      </div>

      <DataTable
        :items="selected.trend"
        :columns="[
          { key: 'date', label: 'Recorded date' },
          { key: 'incomeText', label: 'Income contribution' },
          { key: 'expensesText', label: 'Expense contribution' },
        ]"
        aria-label="Exact current finance trend"
        empty-message="No recorded dates in this currency and window."
        max-height="220px"
        :interactive="!disabled"
        @row-click="emit('inspect', $event.includedRefs)"
      />
    </details>
  </section>
</template>

<style scoped>
.finance-graphs {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.finance-graphs h2 {
  font-size: 19px;
  font-weight: 550;
  letter-spacing: -0.025em;
}
.finance-graphs :deep(.ui-tabs) {
  background: var(--soft);
  padding: 3px;
}
.finance-graphs :deep([role='tab']) {
  min-height: 30px;
  font-size: 13px;
  padding-block: 4px;
}
.plot-caption {
  color: var(--muted);
  font-size: 13px;
  margin: -7px 0 6px;
}
.plot {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 275px;
  padding: 16px;
  gap: 12px;
  background: var(--soft);
  border-radius: 15px;
}
.plot-legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  font-size: 13px;
  gap: 10px;
}
.plot-legend strong {
  font-size: 14px;
  font-weight: 550;
  margin-right: auto;
}
.plot-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.plot-legend i {
  width: 10px;
  height: 10px;
  border-radius: 3px;
  background: var(--chart-ink);
}
.plot-legend span:first-of-type i {
  background: var(--pattern), var(--orange);
}
.chart-frame {
  position: relative;
  width: 100%;
  height: 192px;
  min-width: 0;
}
</style>
