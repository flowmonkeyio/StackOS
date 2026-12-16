<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { UiBadge, UiButton, UiEmptyState, UiIcon, UiLoadingState, UiSidePanel, UiSkeleton } from '@/components/ui'
import { formatUsd } from '@/lib/stackos/format'
import { useCostsStore } from '@/stores/costs'

defineEmits<{ retry: [] }>()
const { history, historyErrors, historyLoading, historyMonths, historyAt, historyEmpty } = storeToRefs(useCostsStore())
const hover = ref('')
const selected = ref('')
const months = computed(() => historyMonths.value.map((ym, index) => {
  const date = new Date(ym + '-01T00:00:00Z')
  const name = date.toLocaleDateString(undefined, { timeZone: 'UTC', month: 'short' })
  const value = history.value.find(row => row.period_start.startsWith(ym))?.total_usd
  const error = historyErrors.value[ym]
  const stamp = historyAt.value[ym]
  const current = index === historyMonths.value.length - 1
  return {
    id: ym, name, title: name + ' ' + ym.slice(0, 4), value, error, current,
    amount: value == null ? '—' : formatUsd(value),
    state: value == null ? 'Unavailable' : error ? 'Stale' : current ? 'Month to date' : 'Recorded',
    time: stamp ? new Date(stamp).toLocaleString() : '',
  }
}))
const peak = computed(() => Math.max(0, ...months.value.map(row => row.value ?? 0)))
const axis = computed(() => {
  if (!peak.value) return 0
  const unit = 10 ** Math.floor(Math.log10(peak.value / 4))
  return Math.ceil(peak.value / (unit * 4)) * unit * 4
})
const failures = computed(() => months.value.filter(row => row.error))
const active = computed(() => months.value.find(row => row.id === selected.value))
const reading = computed(() => months.value.find(row => row.id === hover.value) ?? months.value.at(-1))
onBeforeUpdate(() => {
  if (historyEmpty.value || !active.value || !history.value.length) selected.value = ''
})
</script>

<template>
  <section
    aria-label="12-month history"
    class="spend-history"
  >
    <div class="history-head">
      <h2 class="t-h2">
        12-month history
      </h2>
      <UiButton
        v-if="history.length && !historyEmpty"
        size="sm"
        icon-left="table"
        @click="selected = months.at(-1)?.id ?? ''"
      >
        Monthly detail
      </UiButton>
    </div>
    <div
      class="history-status"
      role="status"
    >
      <UiLoadingState
        v-if="historyLoading"
        inline
        size="sm"
        :label="history.length ? 'Refreshing history…' : 'Loading cost history…'"
      />
      <template v-else-if="failures.length">
        <details class="min-w-0 flex-1">
          <summary class="focus-ring min-h-6 cursor-pointer text-warning-fg">
            History is incomplete · {{ failures.length }} {{ failures.length === 1 ? 'month' : 'months' }} failed
          </summary>
          <ul>
            <li
              v-for="row in failures"
              :key="row.id"
            >
              {{ row.id }} {{ row.error }} {{ row.value != null ? '(stale) ' + row.time : 'Unavailable' }}
            </li>
          </ul>
        </details>
        <UiButton
          size="sm"
          @click="$emit('retry')"
        >
          Retry
        </UiButton>
      </template>
    </div>
    <div
      class="history-plot"
      :aria-busy="historyLoading"
    >
      <UiEmptyState
        v-if="historyEmpty"
        icon="chart-bar"
        title="No cost history yet"
        description="Monthly totals appear after the first recorded cost."
        size="sm"
      />
      <template v-else-if="history.length && reading">
        <div class="history-readout">
          <span>{{ months[0].title }} – {{ months.at(-1)?.title }} · USD</span>
          <span aria-live="polite">{{ reading.name }} · {{ reading.amount }} · {{ reading.state }}</span>
        </div>
        <div class="history-chart">
          <div
            aria-hidden="true"
            class="history-grid"
          >
            <div
              v-for="n in [4, 3, 2, 1, 0]"
              :key="n"
            >
              <span v-if="axis">{{ (axis * n / 4).toLocaleString(undefined, { notation: 'compact', maximumSignificantDigits: 2 }) }}</span>
            </div>
          </div>
          <button
            v-for="row in months"
            :key="row.id"
            class="history-bar focus-ring"
            :class="{ current: row.current, stale: row.error }"
            :data-month="row.id"
            :aria-label="[row.title, row.amount, row.state].join(', ')"
            @click="selected = row.id"
            @mouseenter="hover = row.id"
            @mouseleave="hover = ''"
            @focus="hover = row.id"
            @blur="hover = ''"
          >
            <span
              v-if="row.value != null"
              :style="{ '--amount': (axis ? row.value * 100 / axis : 0) + '%' }"
            />
            <UiIcon
              v-else
              name="alert-triangle"
            />
            <small>{{ row.name }}</small>
          </button>
        </div>
      </template>
      <div
        v-else-if="historyLoading"
        class="grid h-44 content-between py-3"
      >
        <UiSkeleton
          v-for="n in 4"
          :key="n"
          :height="3"
        />
      </div>
      <UiEmptyState
        v-else
        icon="chart-bar"
        title="History unavailable"
        description="Retry to load monthly totals."
        size="sm"
      />
    </div>
    <UiSidePanel
      :model-value="!!active"
      title="Monthly spend"
      description="Recorded totals in USD."
      @close="selected = ''"
    >
      <template v-if="active">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="t-h3">
            {{ active.title }} · {{ active.amount }}
          </h3>
          <UiBadge :tone="active.error ? 'warning' : 'neutral'">
            {{ active.state }}
          </UiBadge>
        </div>
        <p
          v-if="active.error"
          role="status"
          class="mt-3 text-warning-fg"
        >
          {{ active.error }} {{ active.value != null ? 'Last accepted at ' + active.time : 'No reading available.' }}
        </p>
        <table
          class="mt-4 w-full text-left text-sm tabular-nums"
          aria-label="12 monthly spend totals"
        >
          <thead>
            <tr>
              <th scope="col">
                Month
              </th><th scope="col">
                Status
              </th><th
                class="text-right"
                scope="col"
              >
                USD
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in months"
              :key="row.id"
              :class="{ 'bg-bg-surface-alt': row.id === selected }"
              @click="selected = row.id"
            >
              <td>
                <button
                  class="focus-ring min-h-10"
                  :aria-pressed="row.id === selected"
                >
                  {{ row.title }}
                </button>
              </td>
              <td>{{ row.state }}</td><td class="text-right">
                {{ row.amount }}
              </td>
            </tr>
          </tbody>
        </table>
      </template>
      <template #footer>
        <UiButton
          v-if="failures.length"
          :loading="historyLoading"
          @click="$emit('retry')"
        >
          Refresh history
        </UiButton>
        <UiButton @click="selected = ''">
          Close
        </UiButton>
      </template>
    </UiSidePanel>
  </section>
</template>

<style scoped>
.spend-history {
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  padding: var(--inset);
  min-width: 0;
  background: var(--panel);
  border-radius: var(--radius);
  overflow-wrap: anywhere;
}
.history-head, .history-status, .history-readout { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.history-head { min-height: 34px; }
.history-head h2 { font-size: 19px; font-weight: 550; }
.history-status { min-height: 26px; font-size: 13px; }
.history-plot { background: var(--soft); padding: 16px; flex: 1; display: flex; flex-direction: column; justify-content: center; border-radius: 15px; min-height: 248px; }
.history-readout { font-size: 13px; font-variant-numeric: tabular-nums; }
.history-readout > span:first-child { color: var(--muted); }
.history-chart { position: relative; display: flex; flex: 1; min-height: 155px; margin: 22px 0 23px 43px; }
.history-grid { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: space-between; pointer-events: none; }
.history-grid > div { position: relative; height: 1px; border-top: 1px dashed var(--line-strong); }
.history-grid span { position: absolute; right: calc(100% + 8px); white-space: nowrap; color: var(--muted); font-size: 12px; transform: translateY(-50%); }
.history-bar { position: relative; display: flex; align-items: flex-end; justify-content: center; flex: 1; min-width: 0; color: var(--amber); border-radius: 6px; cursor: pointer; }
.history-bar > span { width: 66%; max-width: 48px; height: var(--amount); background: var(--chart-ink); border-radius: 5px; }
.history-bar.current > span { background: var(--pattern), var(--orange); }
.history-bar.stale > span { background: var(--amber-bg); border: 1px dashed var(--amber); }
.history-bar:hover, .history-bar:focus-visible { background: var(--hover); }
.history-bar small { position: absolute; top: calc(100% + 6px); font-size: 12px; color: var(--muted); }
tbody tr { border-top: 1px solid var(--line); cursor: pointer; }
td, th { padding: 3px; overflow-wrap: anywhere; }
@container (max-width: 495px) {
  .history-bar:nth-of-type(even) small { display: none; }
}
@container (max-width: 380px) {
  .history-plot { padding: 12px; }
  .history-chart { flex-direction: column; margin: 30px 15px 0 34px; }
  .history-grid { flex-direction: row-reverse; }
  .history-grid > div { width: 1px; height: auto; border: none; border-left: 1px dashed var(--line-strong); }
  .history-grid span { top: -22px; right: 0; transform: translateX(50%); }
  .history-bar { min-height: 27px; align-items: center; justify-content: start; }
  .history-bar > span { width: var(--amount); max-width: none; height: 16px; }
  .history-bar small, .history-bar:nth-of-type(even) small { display: block; right: calc(100% + 6px); top: auto; white-space: nowrap; }
}
</style>
