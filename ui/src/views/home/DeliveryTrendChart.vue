<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId } from 'vue'
import { BarController, BarElement, CategoryScale, Chart, Filler, LineController, LineElement, LinearScale, PointElement, type ChartConfiguration } from 'chart.js'
import { UiIcon, UiIconButton } from '@/components/ui'
import type { SchemaDeliveryTrendDayOut, SchemaDeliveryTrendMetricsOut } from '@/api'
import { useUsageCanvas, type UsageCanvasFrame } from '@/composables/useUsageCanvas'
import { useUsageFeed } from '@/composables/useUsageFeed'
import { activityDayLabel, deliveryCoverage, deliveryValue, formatDeliveryValue, type deliveryMetrics } from '@/lib/deliveryTrends'

Chart.register(BarController, BarElement, CategoryScale, LinearScale, LineController, LineElement, PointElement, Filler)
const emit = defineEmits<{ inspect: []; quality: [] }>()
const props = defineProps<{ metric: (typeof deliveryMetrics)[number]; totals: SchemaDeliveryTrendMetricsOut; days: SchemaDeliveryTrendDayOut[] }>()
const canvas = ref<HTMLCanvasElement | null>(null)
const plot = ref<HTMLElement | null>(null)
const selected = ref<number | null>(null)
const detailId = `trend-${useId()}`
let chart: Chart<'bar' | 'line'> | null = null
let signature = ''
const feed = useUsageFeed()
const visible = useUsageCanvas(canvas, paint, plot, () => feed?.value.status === 'live')
const values = computed<(number | null)[]>(previous => visible.value ? props.days.map(day => deliveryValue(day, props.metric.key)) : previous ?? [])
const total = computed(() => formatDeliveryValue(deliveryValue(props.totals, props.metric.key), props.metric.key))
const focused = computed(() => selected.value == null ? null : props.days[selected.value] ?? null)
const coverage = computed(() => props.totals[props.metric.key].coverage.status)
const review = computed(() => props.totals.first_review_acceptance)
const caption = computed(() => {
  const key = props.metric.key
  if (key === 'first_review_acceptance' && review.value.reviewed)
    return `${review.value.accepted.toLocaleString('en-US')} of ${review.value.reviewed.toLocaleString('en-US')} tickets`
  const value = deliveryValue(props.totals, key)
  if (coverage.value === 'unavailable') return 'History unavailable'
  if (key === 'first_review_acceptance') return 'No reviews'
  if (value == null || !props.days.length) return ''
  const average = value / props.days.length
  const daily = key === 'work_time' ? formatDeliveryValue(average, key)
    : average > 0 && average < 0.1 ? '<0.1' : average.toLocaleString('en-US', { maximumFractionDigits: 1 })
  return `${daily} per day`
})

function leavePlot(): void {
  if (document.activeElement !== canvas.value) selected.value = null
}
function move(event: KeyboardEvent): void {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    if (!event.repeat) emit('inspect')
    return
  }
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End', 'Escape'].includes(event.key)) return
  event.preventDefault()
  selected.value = event.key === 'Escape' || !props.days.length ? null : event.key === 'Home' ? 0 : event.key === 'End' ? props.days.length - 1
    : Math.max(0, Math.min(props.days.length - 1, (selected.value ?? 0) + (event.key === 'ArrowRight' ? 1 : -1)))
}
function hover(event: MouseEvent): void {
  if (document.activeElement === canvas.value || !props.days.length) return
  const bounds = canvas.value!.getBoundingClientRect()
  selected.value = Math.max(0, Math.min(props.days.length - 1, Math.floor((event.clientX - bounds.left) / bounds.width * props.days.length)))
}
function paint(): UsageCanvasFrame | void {
  if (!canvas.value || !plot.value) return
  const style = getComputedStyle(canvas.value)
  const width = plot.value.clientWidth
  const height = plot.value.clientHeight
  const next = JSON.stringify([values.value, props.days.map(day => day.date), width, height, window.devicePixelRatio, document.documentElement.dataset.theme])
  if (chart && signature === next) return
  signature = next
  const color = style.getPropertyValue(`--${props.metric.token}`).trim()
  const line = props.metric.key === 'first_review_acceptance'
  const config: ChartConfiguration<'bar' | 'line'> = {
    type: line ? 'line' : 'bar',
    data: { labels: props.days.map(day => day.date), datasets: [{
      data: values.value, backgroundColor: line ? `color-mix(in srgb, ${color} 10%, transparent)` : color,
      borderColor: color, borderWidth: line ? 2 : 0, fill: line, pointBackgroundColor: color,
      borderRadius: 2, borderSkipped: false, maxBarThickness: 16, categoryPercentage: 1,
      barPercentage: props.days.length > 55 ? 1 : 0.8,
      pointRadius: props.days.length > 35 ? 0.9 : 2, spanGaps: false,
      // A fixed maximum clips dots at 100%. Let the line use the existing canvas padding.
      clip: line ? false : undefined,
    }] },
    options: {
      responsive: false, animation: false, maintainAspectRatio: false, events: [],
      devicePixelRatio: window.devicePixelRatio || 1,
      scales: { x: { display: false }, y: { display: false, beginAtZero: true, suggestedMax: 1, max: line ? 1 : undefined } },
      plugins: { legend: { display: false }, tooltip: { enabled: false } },
    },
  }
  if (chart) { chart.data = config.data; chart.options = config.options!; chart.resize(width, height); chart.update('none') }
  else { canvas.value.width = width; canvas.value.height = height; chart = new Chart(canvas.value, config) }
  return { scope: JSON.stringify([props.days.map(day => day.date), props.metric.key, width, height]), geometry: JSON.stringify(values.value) }
}
onBeforeUnmount(() => { chart?.destroy(); chart = null })
</script>

<template>
  <figure
    class="delivery-trend"
    :aria-label="metric.label"
    :data-metric="metric.key"
    :data-visible="visible"
    :data-live="feed?.status === 'live'"
  >
    <figcaption>
      <h3>
        <button
          class="focus-ring delivery-trend__label"
          type="button"
          aria-haspopup="dialog"
          :aria-description="`${total}. ${caption}. Inspect the daily trend.`"
          @click="emit('inspect')"
        >
          {{ metric.label }}
          <UiIcon
            v-if="metric.icon"
            :name="metric.icon"
            class="size-[17px] shrink-0"
          />
        </button>
      </h3>
      <div class="delivery-trend__reading">
        <strong
          class="delivery-trend__total"
          :title="`${formatDeliveryValue(deliveryValue(totals, metric.key), metric.key, true)}. ${deliveryCoverage(totals, metric.key)}`"
        >{{ total }}</strong>
        <UiIconButton
          v-if="metric.key === 'first_review_acceptance'"
          size="sm"
          aria-haspopup="dialog"
          aria-label="How first-review acceptance is calculated"
          @click="emit('quality')"
        >
          <UiIcon
            name="info"
            class="size-[18px]"
          />
        </UiIconButton>
      </div>
      <p
        class="delivery-trend__note"
        :title="deliveryCoverage(totals, metric.key)"
      >
        <template v-if="focused">
          {{ activityDayLabel(focused.date) }} · <b>{{ formatDeliveryValue(deliveryValue(focused, metric.key), metric.key) }}</b>
        </template>
        <template v-else>
          {{ caption }}
        </template>
      </p>
    </figcaption>
    <div
      ref="plot"
      class="delivery-trend__plot"
      @mouseleave="leavePlot"
    >
      <canvas
        ref="canvas"
        class="focus-ring"
        role="button"
        aria-haspopup="dialog"
        tabindex="0"
        :aria-describedby="detailId"
        :aria-label="`${metric.label} by day. Use arrow keys, Home or End for exact values. Press Enter to open daily usage.`"
        @focus="selected = days.length ? 0 : null"
        @blur="selected = null"
        @keydown="move"
        @mousemove="hover"
        @click="emit('inspect')"
      />
      <div
        v-if="focused"
        :id="detailId"
        role="tooltip"
        aria-live="polite"
        class="delivery-trend__tooltip"
      >
        <strong>{{ focused.date }}</strong>
        <span>{{ formatDeliveryValue(deliveryValue(focused, metric.key), metric.key, true) }}</span>
        <span v-if="metric.key === 'first_review_acceptance'">{{ focused.first_review_acceptance.accepted }} of {{ focused.first_review_acceptance.reviewed }} tickets</span>
        <span>{{ deliveryCoverage(focused, metric.key) }}</span>
      </div>
      <span
        v-else
        :id="detailId"
        class="sr-only"
      >{{ deliveryCoverage(totals, metric.key) }} Dates use the selected reporting timezone. Work time sums distinct tasks.</span>
    </div>
    <div
      class="delivery-trend__dates"
      aria-hidden="true"
    >
      <span>{{ days[0] ? activityDayLabel(days[0].date) : '—' }}</span>
      <span v-if="days.length > 1">{{ activityDayLabel(days[days.length - 1]!.date) }}</span>
    </div>
  </figure>
</template>

<style scoped>
.delivery-trend {
  min-width: 0;
  margin: 0;
  padding: clamp(14px, 1.05vw, 21px);
  background: var(--panel);
  border-radius: var(--radius);
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-row: span 5;
  grid-template-rows: subgrid;
  row-gap: 0;
  line-height: 1.36;
  position: relative;
  isolation: isolate;
  overflow-wrap: anywhere;
}
figcaption { display: contents; }
.delivery-trend__label {
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 5px;
  width: 100%;
  text-align: left;
  font-weight: 450;
  font-size: clamp(13px, .79vw, 15px);
  line-height: 1.36;
  cursor: pointer;
}
.delivery-trend__label::after { content: ''; position: absolute; inset: 0; border-radius: var(--radius); z-index: 1; }
.delivery-trend__label:hover::after { box-shadow: var(--shadow-xs); }
.delivery-trend__label:focus-visible::after { outline: 2px solid var(--focus); outline-offset: 2px; }
.delivery-trend__label .ui-icon { color: var(--muted); }
.delivery-trend__reading { display: flex; align-items: center; justify-content: space-between; margin-top: 9px; margin-bottom: 2px; }
.delivery-trend__reading button { position: relative; z-index: 2; margin: -4px -5px -4px 0; }
.delivery-trend__total { font-size: clamp(25px, 1.92vw, 34px); letter-spacing: -.035em; line-height: 1.25; font-weight: 545; }
.delivery-trend__note { margin-bottom: 19px; color: var(--muted); font-size: 12px; font-weight: 430; min-height: 1.36em; }
.delivery-trend__note b { color: var(--text); font-weight: 560; }
.delivery-trend__plot { position: relative; height: clamp(40px, 2.8vw, 55px); z-index: 2; }
/* Chart.js retains its last inline size until the plot returns to view. */
.delivery-trend__plot canvas { display: block; width: 100%; height: 100%; max-width: 100%; max-height: 100%; cursor: pointer; }
.delivery-trend__dates { display: flex; justify-content: space-between; gap: 2px; padding-top: 6px; margin-top: 5px; color: var(--muted); border-top: 1px solid var(--line); font-size: 11px; }
.delivery-trend__tooltip {
  position: absolute; bottom: calc(100% + 8px); left: 0; z-index: var(--z-tooltip);
  width: 210px; max-width: 80vw; display: grid; gap: 3px; padding: 9px 12px;
  border-radius: 13px; background: var(--panel); box-shadow: var(--shadow); pointer-events: none;
  color: var(--text); font-size: 12px; line-height: 1.4;
}
.delivery-trend:has([role=tooltip]) { z-index: 1; }
.delivery-trend:nth-child(6n) .delivery-trend__tooltip { left: auto; right: 0; }
@container usage (max-width: 1230px) {
  .delivery-trend__label .ui-icon { display: none; }
  .delivery-trend__label { font-size: 12.5px; }
  .delivery-trend__reading { margin-top: 6px; }
  .delivery-trend__note { margin-bottom: 14px; }
  .delivery-trend__plot { height: clamp(43px, 3.2vw, 64px); }
}
@container usage (max-width: 1020px) {
  .delivery-trend { padding: 12px; }
  .delivery-trend__total { font-size: 24px; }
  .delivery-trend__note, .delivery-trend__dates { font-size: 10.5px; }
}
@container usage (max-width: 894px) {
  .delivery-trend { padding: 16px; }
  .delivery-trend__label { font-size: 14px; }
  .delivery-trend__note { font-size: 12px; }
  .delivery-trend__label .ui-icon { display: block; }
  .delivery-trend:nth-child(3n) .delivery-trend__tooltip { left: auto; right: 0; }
}
@media (max-width: 760px) {
  .delivery-trend { padding: 14px; }
  .delivery-trend__label .ui-icon { display: none; }
  .delivery-trend__label { font-size: 13px; }
  .delivery-trend__note { font-size: 11px; }
  .delivery-trend:nth-child(odd) .delivery-trend__tooltip { left: 0; right: auto; }
  .delivery-trend:nth-child(even) .delivery-trend__tooltip { left: auto; right: 0; }
}
@container usage (max-width: 370px) {
  .delivery-trend { padding: 12px; }
  .delivery-trend__label { font-size: 12px; }
  .delivery-trend__note { font-size: 10.5px; }
}
</style>
