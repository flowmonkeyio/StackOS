<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import { UiButton, UiDialog, UiIcon, UiLoadingState } from '@/components/ui'
import type { AgentStats } from '@/lib/agentActivity'
import { activityDayLabel, deliveryValue } from '@/lib/deliveryTrends'
import { rangeLabel } from './usageViewModel'

const props = defineProps<{ summary: AgentStats | null; loading: boolean; error: string | null; period: string }>()
defineEmits<{ retry: []; choose: [] }>()
const hover = ref(-1)
const selected = ref(-1)
const days = computed(() => props.summary?.delivery_trends.daily ?? [])
onBeforeUpdate(() => {
  if (!days.value.length) {
    selected.value = -1
    hover.value = -1
  }
})
const count = computed(() => Math.min(8, days.value.length))
type Metric = 'completed_tasks' | 'stops'
function aggregate(rows: AgentStats['delivery_trends']['daily'], key: Metric) {
  const values = rows.map(row => deliveryValue(row, key))
  const known = values.filter((value): value is number => value !== null)
  const total = known.length ? known.reduce((sum, value) => sum + value, 0) : null
  const partial = known.length < values.length && total !== null
  return { total, label: total == null ? 'N/A' : total.toLocaleString() + (partial ? '+' : ''), partial }
}
const bars = computed(() => Array.from({ length: count.value }, (_, index) => {
  const size = days.value.length / count.value
  const rows = days.value.slice(Math.ceil(index * size), Math.ceil((index + 1) * size))
  const done = aggregate(rows, 'completed_tasks')
  const stops = aggregate(rows, 'stops')
  const date = rows.at(-1)!.date
  const range = rangeLabel(rows[0]!.date, date)
  return { done, stops, date, range, label: range + ' · ' + done.label + ' completed, ' + stops.label + ' stops' }
}))
const maximum = computed(() => {
  const max = Math.max(1, ...bars.value.map(({ done, stops }) => (done.total ?? 0) + (stops.total ?? 0)))
  const step = max > 60 ? 20 : 5
  return Math.ceil(max / step) * step
})
const totals = computed(() => props.summary?.delivery_trends.totals)
const partial = computed(() => bars.value.some(row => row.done.partial || row.stops.partial))
const stale = computed(() => props.summary && props.error)
</script>

<template>
  <section
    class="activity"
    aria-label="Delivery activity"
    :aria-busy="loading"
  >
    <h2>Delivery activity</h2>
    <p>
      <span v-if="summary">{{ days.length > 8 ? 'Totals by period' : 'Daily totals' }} <template v-if="summary.end_date">through {{ activityDayLabel(summary.end_date) }}</template></span>
      <span
        v-if="loading && summary"
        role="status"
      > · Refreshing…</span>
    </p>
    <div
      v-if="error"
      role="alert"
      class="flex flex-wrap items-center justify-between gap-2 text-sm text-warning-fg"
    >
      <span>{{ stale ? 'Showing previous activity.' : 'Activity unavailable.' }}</span>
      <UiButton
        size="sm"
        :loading="loading"
        @click="$emit('retry')"
      >
        Retry
      </UiButton>
    </div>
    <UiLoadingState
      v-if="loading && !summary"
      label="Loading delivery activity…"
      shape="summary"
    />
    <div
      v-else-if="summary"
      class="plot"
    >
      <div class="plot-top">
        <button
          type="button"
          class="focus-ring"
          aria-haspopup="dialog"
          @click="$emit('choose')"
        >
          {{ period }} <UiIcon
            name="chevron-down"
            :size="13"
          />
        </button>
        <div><span>Done</span><span>Stops</span></div>
      </div>
      <div
        v-if="bars.length"
        class="bars"
      >
        <div
          v-for="n in 6"
          :key="n"
          class="rule"
          aria-hidden="true"
          :style="{ bottom: (n - 1) * 20 + '%' }"
        >
          <small>{{ maximum * (n - 1) / 5 }}</small>
        </div>
        <button
          v-for="(bar, index) in bars"
          :key="bar.date"
          type="button"
          class="bar-pair focus-ring"
          :aria-label="bar.label"
          @focus="hover = index"
          @blur="hover = -1"
          @mouseenter="hover = index"
          @mouseleave="hover = -1"
          @click="selected = index"
        >
          <span
            v-if="bar.stops.total"
            class="stops"
            :style="{ height: bar.stops.total * 100 / maximum + '%' }"
          />
          <span
            v-if="bar.done.total"
            class="done"
            :style="{ height: bar.done.total * 100 / maximum + '%' }"
          />
          <span
            v-if="bar.stops.total === null || bar.done.total === null"
            class="gap"
          >–</span>
          <small>{{ Number(bar.date.slice(-2)) }}</small>
        </button>
        <span
          v-if="bars[hover]"
          class="datatip"
        >{{ bars[hover]?.label }}</span>
      </div>
      <p v-else>
        No daily activity reported for this period.
      </p>
      <small v-if="partial">+ includes only days with recorded counts.</small>
    </div>
    <UiDialog
      v-if="summary && bars.length"
      :model-value="selected >= 0"
      title="Delivery activity"
      description="Completed tasks and recorded stops in each interval. A task can stop more than once."
      @close="selected = -1"
    >
      <table>
        <thead>
          <tr><th>Period</th><th>Completed</th><th>Stops</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="(bar, index) in bars"
            :key="bar.date"
            :class="{ chosen: selected === index }"
          >
            <td>{{ bar.range }}</td><td>{{ bar.done.label }}</td><td>{{ bar.stops.label }}</td>
          </tr>
        </tbody>
        <tfoot v-if="totals">
          <tr><th>Total</th><th>{{ deliveryValue(totals, 'completed_tasks') ?? 'N/A' }}</th><th>{{ deliveryValue(totals, 'stops') ?? 'N/A' }}</th></tr>
        </tfoot>
      </table>
      <small v-if="partial">+ includes only days with recorded counts.</small>
      <template #footer>
        <UiButton @click="selected = -1">
          Close
        </UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.activity { display: flex; flex-direction: column; padding: var(--inset); gap: 5px; border-radius: var(--radius); background: var(--panel); min-width: 0; min-height: 325px; container: activity / inline-size; }
h2 { font-size: 20px; font-weight: 550; letter-spacing: -.025em; }
p { font-size: 14px; color: var(--muted); margin: 0 0 14px; }
.plot { display: flex; flex-direction: column; flex: 1; background: var(--soft); border-radius: calc(var(--radius) - 4px); padding: 15px; gap: 6px; }
.plot-top, .plot-top button, .plot-top div, .plot-top span { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.plot-top { justify-content: space-between; gap: 6px; font-size: 13px; }
.plot-top button { gap: 5px; font-weight: 500; min-height: 28px; }
.plot-top div { font-size: 11px; }
.plot-top span { gap: 5px; }
.plot-top span::before { content: ''; width: 9px; height: 9px; border-radius: 2px; background: var(--chart-ink); }
.plot-top span + span::before { background: var(--orange); }
.bars { position: relative; flex: 1; display: flex; align-items: stretch; justify-content: space-around; margin: 26px 1px 22px 30px; min-height: 140px; gap: clamp(3px, 1.6cqw, 12px); }
.rule { position: absolute; inset-inline: 0; border-bottom: 1px dashed var(--line-strong); height: 0; }
.rule small { position: absolute; right: calc(100% + 7px); transform: translateY(-50%); font-size: 11px; }
.bar-pair { position: relative; display: flex; flex: 1; flex-direction: column; justify-content: end; align-items: center; gap: 2px; max-width: 44px; min-width: 0; }
.bar-pair span { border-radius: 5px; width: 100%; }
.stops { background: var(--pattern), var(--chart-red); }
.done { background: var(--chart-ink); }
.bar-pair small { position: absolute; top: calc(100% + 7px); font-size: 11px; }
.bar-pair:hover span { opacity: .82; }
.datatip { position: absolute; top: 2px; padding: 6px 10px; color: var(--panel); background: var(--text); font-size: 12px; border-radius: 6px; pointer-events: none; box-shadow: var(--shadow); }
table { width: 100%; font-variant-numeric: tabular-nums; font-size: 13px; }
th, td { text-align: right; padding: 10px 5px; border-block-end: 1px solid var(--line); }
th:first-child, td:first-child { text-align: left; }
.chosen { background: var(--accent-bg); }
@container activity (max-width: 330px) {
  .plot { padding: 12px 8px; }
  .plot-top { font-size: 12px; }
  .plot-top div { font-size: 10.5px; gap: 7px; }
  p { font-size: 13px; }
  h2 { font-size: 18px; }
}
</style>
