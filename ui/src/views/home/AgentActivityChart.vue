<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId } from 'vue'
import { useUsageCanvas, type UsageCanvasFrame } from '@/composables/useUsageCanvas'
import { useUsageFeed } from '@/composables/useUsageFeed'
import { BarController, BarElement, CategoryScale, Chart, LinearScale, type ChartOptions, type Plugin } from 'chart.js'
import { UiButton, UiButtonGroup, UiIcon, UiIconButton } from '@/components/ui'
import { exactUsage, fieldCoverage, formatTokens, formatUsage, usageValue, type AgentStatsDay, type AgentStatsMetrics, type UsageField } from '@/lib/agentActivity'
import { activityDayLabel } from '@/lib/deliveryTrends'
import { tokenOptions } from './usageViewModel'

Chart.register(BarController, BarElement, CategoryScale, LinearScale)
const props = defineProps<{ days: AgentStatsDay[]; totals?: AgentStatsMetrics; timezone: string; range?: string }>()
const emit = defineEmits<{ table: []; inspect: [date: string] }>()
const field = defineModel<UsageField>('field', { default: 'total' })
const selected = ref<number | null>(null)
const canvas = ref<HTMLCanvasElement | null>(null)
const plot = ref<HTMLElement | null>(null)
const detailId = `daily-values-${useId()}`
let chart: Chart<'bar'> | null = null
let paintedData = ''
let paintedLayout = ''
const feed = useUsageFeed()
const visible = useUsageCanvas(canvas, paint, plot, () => feed?.value.status === 'live')
const fields = tokenOptions.slice(1)
const series = computed<{ key: UsageField; label: string; color: string; values: (number | null)[] }[]>(previous => visible.value
  ? fields.filter(item => field.value === 'total' || item.key === field.value).map(item => ({ ...item, values: props.days.map(day => usageValue(day, item.key)) }))
  : previous ?? [])
const dataKey = computed(() => JSON.stringify([series.value, props.days.map(day => day.date), field.value, props.timezone]))
const focused = computed(() => selected.value == null ? null : props.days[selected.value] ?? null)
const selectedField = computed(() => tokenOptions.find(item => item.key === field.value) ?? tokenOptions[0])
const measured = computed(() => props.days.filter(day => usageValue(day, field.value) !== null).length)

function layoutKey(width: number, height: number) {
  return JSON.stringify([width, height, window.devicePixelRatio, document.documentElement.dataset.theme])
}
function cachePattern(color: string, ink: string) {
  if (typeof CanvasRenderingContext2D === 'undefined') return color
  const tile = document.createElement('canvas')
  tile.width = tile.height = 8
  const ctx = tile.getContext('2d')
  if (!ctx) return color
  ctx.fillStyle = color
  ctx.fillRect(0, 0, 8, 8)
  ctx.strokeStyle = ink
  ctx.globalAlpha = 0.2
  ctx.lineWidth = 1.5
  ctx.moveTo(-1, 1); ctx.lineTo(1, -1)
  ctx.moveTo(-1, 9); ctx.lineTo(9, -1)
  ctx.moveTo(7, 9); ctx.lineTo(9, 7)
  ctx.stroke()
  return ctx.createPattern(tile, 'repeat') ?? color
}
// Minimum positive segment sizes are display geometry only. Keep one contiguous
// stack, reserving each tiny segment's space so neighbors cannot cover it.
const positiveMarks: Plugin<'bar'> = {
  id: 'positive-token-marks',
  afterDatasetsUpdate(chart) {
    if (field.value !== 'total') return
    const scale = chart.scales.y!
    const baseline = scale.getPixelForValue(0)
    props.days.forEach((_, index) => {
      const segments = chart.data.datasets.flatMap((dataset, datasetIndex) => {
        const value = dataset.data[index]
        const bar = chart.getDatasetMeta(datasetIndex).data[index] as BarElement | undefined
        return typeof value === 'number' && value > 0 && bar
          ? [{ bar, height: Math.max(2, Math.abs(baseline - scale.getPixelForValue(value))) }] : []
      })
      const total = segments.reduce((sum, segment) => sum + segment.height, 0)
      const overflow = total - (baseline - chart.chartArea.top)
      // A full-height stack borrows only the extra minimum-size pixels from
      // its largest segment, keeping all positives inside the same plot.
      if (overflow > 0 && segments.length) {
        const largest = segments.reduce((a, b) => a.height > b.height ? a : b)
        largest.height = Math.max(2, largest.height - overflow)
      }
      let base = baseline
      for (const segment of segments) {
        Object.assign(segment.bar, { base, y: base - segment.height, height: segment.height })
        base -= segment.height
      }
    })
  },
}
function focusDay(index: number): void { selected.value = props.days.length ? index : null }
function leavePlot(): void {
  if (document.activeElement !== canvas.value) selected.value = null
}
function moveDay(event: KeyboardEvent): void {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    if (!event.repeat && focused.value) emit('inspect', focused.value.date)
    return
  }
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End', 'Escape'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'Escape') { selected.value = null; return }
  focusDay(event.key === 'Home' ? 0 : event.key === 'End' ? props.days.length - 1 : Math.max(0, Math.min(props.days.length - 1, (selected.value ?? 0) + (event.key === 'ArrowRight' ? 1 : -1))))
}
function pointDay(event: MouseEvent): AgentStatsDay | undefined {
  // Focus can select a day before the first paint or while the scale is stale.
  const scale = chart?.scales.x
  if (!visible.value || !canvas.value || !plot.value || !props.days.length || !scale || !(scale.right > scale.left)) return
  if (paintedData !== dataKey.value || paintedLayout !== layoutKey(plot.value.clientWidth, plot.value.clientHeight)) return
  const bounds = canvas.value.getBoundingClientRect()
  const pixel = event.clientX - bounds.left
  if (!(pixel >= 0 && pixel < bounds.width)) return
  const index = scale.getValueForPixel(pixel)
  if (index == null || !Number.isInteger(index)) return
  // Chart.js extrapolates outside the axis. Keep the canvas gutters on their nearest day.
  const position = pixel < scale.left ? 0 : pixel >= scale.right ? props.days.length - 1 : index
  const day = props.days[position]
  if (day) selected.value = position
  return day
}
function hover(event: MouseEvent) {
  if (document.activeElement !== canvas.value) pointDay(event)
}
let startTouch: number | null = null
let scrubbed = false
function start(event: PointerEvent) {
  scrubbed = false
  startTouch = event.pointerType === 'touch' ? event.clientX : null
}
function scrub(event: PointerEvent) {
  if (startTouch === null || (!scrubbed && Math.abs(event.clientX - startTouch) < 8)) return
  scrubbed = true
  pointDay(event)
}
function inspect(event: MouseEvent) {
  if (scrubbed) { scrubbed = false; return }
  const day = pointDay(event)
  if (day) emit('inspect', day.date)
}
function paint(): UsageCanvasFrame | void {
  if (!canvas.value || !plot.value) return
  const style = getComputedStyle(canvas.value)
  const width = plot.value.clientWidth
  const height = plot.value.clientHeight
  const layout = layoutKey(width, height)
  if (chart && paintedData === dataKey.value && paintedLayout === layout) return
  const token = (name: string) => style.getPropertyValue(`--${name}`).trim()
  const year = props.days.length > 120
  const dense = props.days.length > 60
  const tickCount = Math.max(2, Math.min(6, Math.floor((width - 50) / 58)))
  const data = {
    labels: props.days.map(day => activityDayLabel(day.date)),
    datasets: series.value.map(item => ({ label: item.label, data: item.values,
      backgroundColor: item.key === 'cache_read' ? cachePattern(token(item.color), token('panel')) : token(item.color),
      borderSkipped: false as const,
      stack: field.value === 'total' ? 'tokens' : undefined,
      borderRadius: year ? 0 : dense ? 2 : 4, maxBarThickness: 46, categoryPercentage: 1, barPercentage: year ? 1 : dense ? 0.77 : 0.69 })),
  }
  const options: ChartOptions<'bar'> = {
    responsive: false, maintainAspectRatio: false, animation: false, events: [], devicePixelRatio: window.devicePixelRatio || 1,
    layout: { padding: { top: 8, left: 3, right: 3 } },
    scales: {
      x: { stacked: field.value === 'total', grid: { display: false },
        afterBuildTicks(axis) {
          const ticks = axis.ticks
          if (ticks.length > tickCount) axis.ticks = Array.from({ length: tickCount }, (_, i) => ticks[Math.round(i * (ticks.length - 1) / (tickCount - 1))]!)
        },
        ticks: { color: token('muted'), font: { family: style.fontFamily, size: 11 }, autoSkip: false, maxRotation: 0 }, border: { color: token('line-strong') } },
      y: { stacked: field.value === 'total', beginAtZero: true, suggestedMax: 1,
        grid: { color: token('line-strong') }, border: { display: false, dash: [3, 3] },
        ticks: { color: token('muted'), maxTicksLimit: 5, precision: 0, font: { family: style.fontFamily, size: 11 },
          callback: tick => formatTokens(Number(tick)).replace(/\.00([MB])$/, '$1') } },
    },
    plugins: { legend: { display: false }, tooltip: { enabled: false } },
  }
  if (chart) { chart.data = data; chart.options = options; chart.resize(width, height); chart.update('none') }
  else { canvas.value.width = width; canvas.value.height = height; chart = new Chart(canvas.value, { type: 'bar', data, options, plugins: [positiveMarks] }) }
  paintedData = dataKey.value
  paintedLayout = layout
  return { scope: JSON.stringify([props.days.map(day => day.date), field.value, props.timezone, width, height]), geometry: JSON.stringify(series.value.map(item => item.values)) }
}
onBeforeUnmount(() => { chart?.destroy(); chart = null })
</script>

<template>
  <figure
    :data-visible="visible"
    :data-live="feed?.status === 'live'"
    class="activity-chart"
    aria-label="Daily recorded agent usage"
  >
    <figcaption>
      <h3>Daily tokens</h3>
      <div class="flex items-center gap-2">
        <span>{{ range }}</span>
        <UiIconButton
          size="sm"
          variant="secondary"
          aria-label="Daily usage table"
          title="Daily usage table"
          aria-haspopup="dialog"
          @click="emit('table')"
        >
          <UiIcon
            name="table"
            class="size-[18px]"
          />
        </UiIconButton>
      </div>
    </figcaption>
    <UiButtonGroup
      aria-label="Token metric"
      :attached="false"
      class="activity-chart__metrics"
    >
      <UiButton
        v-for="option in tokenOptions"
        :key="option.key"
        size="sm"
        :variant="field === option.key ? 'primary' : 'secondary'"
        :aria-pressed="field === option.key"
        :title="exactUsage(totals, option.key)"
        :aria-description="exactUsage(totals, option.key)"
        @click="field = option.key; selected = null"
      >
        <span class="flex items-center gap-1.5">
          <span
            v-if="option.color"
            class="activity-chart__swatch"
            :style="{ backgroundColor: `var(--${option.color})` }"
            :class="{ striped: option.key === 'cache_read' }"
            aria-hidden="true"
          />
          {{ option.label }}
        </span> <b>{{ formatUsage(usageValue(totals, option.key)) }}</b>
      </UiButton>
    </UiButtonGroup>
    <div class="activity-chart__well">
      <div
        ref="plot"
        class="activity-chart__plot"
        @mouseleave="leavePlot"
      >
        <canvas
          ref="canvas"
          class="focus-ring"
          role="button"
          aria-haspopup="dialog"
          tabindex="0"
          :aria-describedby="detailId"
          :aria-label="`${selectedField.label} tokens per day. ${field === 'total' ? 'Small positive components have a minimum visible mark. ' : ''}Use Left and Right arrow keys, Home or End to inspect exact daily values. Press Enter to open a day.`"
          @focus="focusDay(0)"
          @blur="selected = null"
          @keydown="moveDay"
          @mousemove="hover"
          @pointerdown="start"
          @pointermove="scrub"
          @pointerup="startTouch = null"
          @pointercancel="startTouch = null; selected = null"
          @click="inspect"
        />
        <div
          v-if="focused"
          :id="detailId"
          class="activity-chart__tooltip"
          :class="{ 'is-end': selected! >= days.length / 2 }"
          role="tooltip"
          aria-label="Daily usage details"
          aria-live="polite"
        >
          <strong>{{ focused.date }}</strong>
          <ul>
            <li
              v-for="item in fields"
              :key="item.key"
            >
              <span
                class="activity-chart__swatch"
                :class="{ striped: item.key === 'cache_read' }"
                :style="{ backgroundColor: `var(--${item.color})` }"
                aria-hidden="true"
              />
              <span>{{ item.label }}</span><b :title="fieldCoverage(focused, item.key)">{{ formatUsage(usageValue(focused, item.key), false) }}</b>
            </li>
          </ul>
          <footer>Total: {{ formatUsage(usageValue(focused, 'total'), false) }}</footer>
          <p v-if="focused.reported_usage.input_with_unknown_cache">
            Includes {{ formatTokens(focused.reported_usage.input_with_unknown_cache, false) }} input tokens with unknown cache split.
          </p>
          <p v-if="focused.coverage.usage_unavailable_attempts">
            Usage missing for {{ focused.coverage.usage_unavailable_attempts }} {{ focused.coverage.usage_unavailable_attempts === 1 ? 'attempt' : 'attempts' }}.
          </p>
          <p v-if="!focused.launch_attempts">
            No records
          </p>
        </div>
        <span
          v-else
          :id="detailId"
          class="sr-only"
        >Hover a bar or focus the chart and use arrow keys for exact values.</span>
        <p
          v-if="!measured && !focused"
          class="activity-chart__empty"
        >
          {{ totals?.launch_attempts ? selectedField.label + ' tokens unavailable' : 'No recorded usage in this date range.' }}
        </p>
      </div>
      <p
        v-if="measured && measured < days.length"
        class="activity-chart__gaps"
      >
        {{ measured }} of {{ days.length }} days reported. Missing days are shown as gaps.
      </p>
    </div>
  </figure>
</template>

<style scoped>
.activity-chart { min-width: 0; display: flex; flex-direction: column; gap: 16px; margin: 0; padding: var(--inset); background: var(--panel); border-radius: var(--radius); min-height: 382px; }
figcaption { display: flex; justify-content: space-between; gap: 5px 10px; flex-wrap: wrap; align-items: center; min-height: 39px; color: var(--muted); font-size: 12px; }
h3 { color: var(--text); font-size: 20px; line-height: 1.3; font-weight: 560; letter-spacing: -.022em; }
.activity-chart__metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 7px; }
.activity-chart__metrics button { min-width: 0; padding: 10px 6px; background: var(--soft); color: var(--muted); border-radius: 11px; line-height: 1.25; font-size: 12.5px; font-weight: 440; }
.activity-chart__metrics :deep(.ui-button__label) { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 5px 10px; }
.activity-chart__metrics b { color: var(--text); font-weight: 560; font-size: 14px; }
.activity-chart__metrics button:hover { background: var(--hover); }
.activity-chart__metrics button[aria-pressed=true] { background: var(--active-ink); color: var(--nav-ink); }
.activity-chart__metrics button[aria-pressed=true] b { color: inherit; }
.activity-chart__metrics button[aria-pressed=true] .activity-chart__swatch { outline: 1px solid var(--nav-ink); outline-offset: 1px; }
.activity-chart__swatch { display: inline-block; width: 10px; height: 10px; border-radius: 3px; flex: none; }
.striped { background-image: repeating-linear-gradient(135deg, color-mix(in srgb, var(--panel) 20%, transparent) 0 1.45px, transparent 1.45px 5.8px); }
.activity-chart__well { flex: 1; display: flex; flex-direction: column; background: var(--soft); border-radius: 16px; padding: 12px; }
.activity-chart__plot { flex: 1; position: relative; min-height: 206px; }
/* Chart.js retains its last inline size until the plot returns to view. */
.activity-chart__plot canvas { display: block; position: absolute; inset: 0; width: 100%; height: 100%; max-width: 100%; max-height: 100%; cursor: pointer; touch-action: pan-y pinch-zoom; }
.activity-chart__tooltip { position: absolute; top: 2px; right: 4px; width: 193px; max-width: 100%; display: grid; gap: 5px; padding: 12px 14px; border-radius: 13px; background: var(--panel); box-shadow: var(--shadow); font-size: 12px; color: var(--muted); pointer-events: none; overflow-wrap: anywhere; }
.activity-chart__tooltip.is-end { right: auto; left: 4px; }
.activity-chart__tooltip :is(strong, footer, b) { color: var(--text); font-weight: 560; }
.activity-chart__tooltip li { display: grid; grid-template-columns: 10px auto minmax(0, 1fr); align-items: center; gap: 6px; padding-block: 2px; }
.activity-chart__tooltip li b { text-align: right; }
.activity-chart__tooltip footer { border-top: 1px solid var(--line); padding-top: 4px; text-align: right; }
.activity-chart__empty { pointer-events: none; position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); width: fit-content; max-width: 90%; padding: 4px 8px; background: var(--soft); border-radius: 8px; color: var(--muted); text-align: center; font-size: 13px; }
.activity-chart__gaps { margin-top: 4px; color: var(--muted); font-size: 12px; text-align: center; }
@container usage (max-width: 1230px) {
  .activity-chart { gap: 13px; }
  h3 { font-size: 18px; }
  .activity-chart__metrics :deep(.ui-button__label) { flex-direction: column; }
}
@container usage (max-width: 894px) {
  .activity-chart { min-height: 350px; }
  .activity-chart__metrics :deep(.ui-button__label) { flex-direction: row; }
}
@media (max-width: 760px) {
  .activity-chart__metrics { gap: 4px; }
  .activity-chart__metrics button { font-size: 11px; padding: 10px 3px; }
  .activity-chart__metrics b { font-size: 12px; }
  .activity-chart__metrics :deep(.ui-button__label) { flex-direction: column; }
  .activity-chart__swatch { width: 7px; height: 7px; }
  .activity-chart__well { padding-inline: 5px; }
  .activity-chart__tooltip { font-size: 11px; }
}
@container usage (max-width: 370px) {
  .activity-chart__metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .activity-chart__metrics :deep(.ui-button__label) { flex-direction: row; }
}
</style>
