<script setup lang="ts">
import { computed, nextTick, ref, type VNode } from 'vue'
import { UiButton, UiDialog, UiIcon, UiIconButton, UiSidePanel } from '@/components/ui'
import { exactUsage, formatUsage, usageValue, type AgentStats } from '@/lib/agentActivity'
import { deliveryCoverage, deliveryMetrics, deliveryValue, formatDeliveryValue, type DeliveryMetric } from '@/lib/deliveryTrends'
import { reportDays, tokenOptions } from './usageViewModel'
import UsageStatus from './UsageStatus.vue'
import UsageSwitch from './UsageSwitch.vue'

const props = defineProps<{ summary: AgentStats; range: string; error: string | null; loading: boolean }>()
defineEmits<{ retry: [] }>()
const qualityOpen = ref(false)
const tableOpen = ref(false)
const selectedDate = ref('')
const review = computed(() => props.summary.delivery_trends.totals.first_review_acceptance)
const days = computed(() => selectedDate.value || tableOpen.value ? reportDays(props.summary) : [])
const index = computed(() => days.value.findIndex(day => day.date === selectedDate.value))
const selected = computed(() => days.value[index.value])
const modes = [{ key: 'delivery', label: 'Delivery' }, { key: 'tokens', label: 'Tokens' }] as const
type Mode = typeof modes[number]['key']
const mode = ref<Mode>('delivery')
const highlight = ref<DeliveryMetric>()
const table = ref<HTMLTableElement>()
const tableDescription = computed(() => `${props.range} · ${days.value.length} ${days.value.length === 1 ? 'day' : 'days'}`)
const columns = computed(() => mode.value === 'tokens' ? tokenOptions : deliveryMetrics)

function showTable(metric?: DeliveryMetric) {
  highlight.value = metric
  mode.value = metric ? 'delivery' : 'tokens'
  tableOpen.value = true
}

async function switchMode(value: Mode) {
  if (value === mode.value) return
  const el = table.value
  const body = el?.closest('.ui-sidepanel__body')
  const header = el?.tHead
  mode.value = value
  if (!el || !body?.scrollTop || !header) return
  const cutoff = body.getBoundingClientRect().top + (getComputedStyle(header).position === 'absolute' ? 0 : header.offsetHeight)
  const row = Array.from(el.tBodies[0]!.rows).find(item => item.getBoundingClientRect().bottom > cutoff + 3)
  if (row) {
    const top = row.getBoundingClientRect().top
    await nextTick()
    if (row.isConnected) body.scrollTop += row.getBoundingClientRect().top - top
  }
}
function changeDay(delta: number) {
  const day = days.value[index.value + delta]
  if (day) selectedDate.value = day.date
}
function dayKeys(event: KeyboardEvent) {
  if (event.altKey || event.ctrlKey || event.metaKey || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return
  event.preventDefault()
  changeDay(event.key === 'ArrowLeft' ? -1 : 1)
}
function dayFrame(node: VNode) {
  return (node.el as HTMLElement).closest<HTMLElement>('[role=dialog]')
}
defineExpose({
  open: computed(() => tableOpen.value || qualityOpen.value || Boolean(selected.value)),
  showTable,
  showQuality: () => { qualityOpen.value = true },
  showDay: (date: string) => { selectedDate.value = date },
})
</script>

<template>
  <UiDialog
    v-model="qualityOpen"
    title="First-review acceptance"
  >
    <div class="space-y-3">
      <p v-if="review.reviewed">
        {{ review.accepted.toLocaleString('en-US') }} of {{ review.reviewed.toLocaleString('en-US') }} reviewed tickets passed on the first review.
        {{ (review.reviewed - review.accepted).toLocaleString('en-US') }} needed at least one change.
      </p>
      <p v-else>
        {{ review.coverage.status === 'unavailable' ? 'Review history unavailable.' : 'No first reviews recorded in this period.' }}
      </p>
      <p class="text-fg-muted">
        Each ticket counts once, on the date of its first approval or request for changes.
        Blocked and failed reviews are excluded. A ticket can receive several requests for changes.
      </p>
      <UsageStatus
        :error="error"
        :loading="loading"
        retained
        @retry="$emit('retry')"
      />
    </div>
    <template #footer="{ close }">
      <UiButton @click="close">
        Close
      </UiButton>
    </template>
  </UiDialog>
  <UiSidePanel
    v-model="tableOpen"
    title="Daily usage"
    :description="tableDescription"
    size="xl"
  >
    <template #header="{ titleId, descriptionId }">
      <div class="daily-header">
        <div>
          <h2
            :id="titleId"
            class="ui-sidepanel__title"
          >
            Daily usage
          </h2>
          <p
            :id="descriptionId"
            class="text-[13px] text-fg-muted"
          >
            {{ tableDescription }}
          </p>
        </div>
        <UsageSwitch
          :options="modes"
          :value="mode"
          label="Daily usage view"
          @change="switchMode"
        />
      </div>
      <UsageStatus
        :error="error"
        :loading="loading"
        retained
        @retry="$emit('retry')"
      />
    </template>
    <table
      v-if="days.length"
      ref="table"
      class="daily-table"
      :class="{ 'token-data': mode === 'tokens' }"
      :aria-label="mode === 'tokens' ? 'Daily tokens' : 'Daily delivery'"
    >
      <thead>
        <tr>
          <th scope="col">
            Date
          </th>
          <th
            v-for="column in columns"
            :key="column.key"
            scope="col"
            :class="{ hit: column.key === highlight }"
          >
            {{ column.label }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="day in days"
          :key="day.date"
        >
          <th
            scope="row"
            :title="day.date"
          >
            <time :datetime="day.date">{{ day.label }}</time>
          </th>
          <template v-if="mode === 'tokens' && day.tokens?.launch_attempts">
            <td
              v-for="option in tokenOptions"
              :key="option.key"
              :title="exactUsage(day.tokens, option.key)"
              :aria-label="exactUsage(day.tokens, option.key)"
            >
              <small aria-hidden="true">{{ option.label }}</small>
              {{ formatUsage(usageValue(day.tokens, option.key), false) }}
            </td>
          </template>
          <template v-else-if="mode === 'delivery' && day.delivery">
            <td
              v-for="metric in deliveryMetrics"
              :key="metric.key"
              :class="{ hit: metric.key === highlight }"
              :title="formatDeliveryValue(deliveryValue(day.delivery, metric.key), metric.key, true)"
            >
              <small aria-hidden="true">{{ metric.label }}</small>
              {{ formatDeliveryValue(deliveryValue(day.delivery, metric.key), metric.key) }}
              <span
                v-if="metric.key === 'first_review_acceptance' && day.delivery.first_review_acceptance.reviewed"
                class="daily-denominator"
              >
                {{ day.delivery.first_review_acceptance.accepted }} of {{ day.delivery.first_review_acceptance.reviewed }}
              </span>
            </td>
          </template>
          <td
            v-else
            :colspan="columns.length"
            class="no-records"
          >
            No records
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else>
      No records
    </p>
    <template #footer="{ close }">
      <UiButton @click="close">
        Close
      </UiButton>
    </template>
  </UiSidePanel>
  <UiDialog
    :model-value="!!selected"
    :title="`${selected?.label} · Recorded usage`"
    :description="`${index + 1} of ${days.length} days · ${summary.timezone}`"
    size="sm"
    @close="selectedDate = ''"
  >
    <div
      v-if="selected"
      class="daily-record"
      aria-live="polite"
      aria-atomic="true"
      @vue:mounted="(node: VNode) => dayFrame(node)?.addEventListener('keydown', dayKeys)"
      @vue:before-unmount="(node: VNode) => dayFrame(node)?.removeEventListener('keydown', dayKeys)"
    >
      <span class="sr-only">{{ selected.date }}</span>
      <dl v-if="selected.tokens?.launch_attempts">
        <template
          v-for="field in tokenOptions"
          :key="field.key"
        >
          <dt>{{ field.label }}</dt>
          <dd :title="exactUsage(selected.tokens, field.key)">
            {{ formatUsage(usageValue(selected.tokens, field.key), false) }}{{ usageValue(selected.tokens, field.key) == null ? '' : ' tokens' }}
          </dd>
        </template>
      </dl>
      <p v-else>
        No recorded usage for this day.
      </p>
      <p
        v-if="selected.tokens?.reported_usage.input_with_unknown_cache"
        class="text-xs text-fg-muted"
      >
        Includes {{ formatUsage(selected.tokens.reported_usage.input_with_unknown_cache, false) }} input tokens with unknown cache split.
      </p>
      <dl v-if="selected.delivery">
        <template
          v-for="metric in deliveryMetrics"
          :key="metric.key"
        >
          <dt>{{ metric.label }}</dt>
          <dd :title="deliveryCoverage(selected.delivery, metric.key)">
            {{ formatDeliveryValue(deliveryValue(selected.delivery, metric.key), metric.key) }}
            <span v-if="metric.key === 'first_review_acceptance' && selected.delivery.first_review_acceptance.reviewed">
              ({{ selected.delivery.first_review_acceptance.accepted }} of {{ selected.delivery.first_review_acceptance.reviewed }})
            </span>
            <small v-if="metric.key === 'work_time' && selected.delivery.work_time.total_seconds != null">
              {{ formatDeliveryValue(selected.delivery.work_time.total_seconds, metric.key, true) }}
            </small>
          </dd>
        </template>
      </dl>
      <UsageStatus
        :error="error"
        :loading="loading"
        retained
        @retry="$emit('retry')"
      />
    </div>
    <template #footer="{ close }">
      <UiButton
        variant="ghost"
        @click="close"
      >
        Close
      </UiButton>
      <UiIconButton
        aria-label="Previous day"
        title="Previous day"
        variant="secondary"
        :aria-disabled="index <= 0"
        @click="changeDay(-1)"
      >
        <UiIcon
          name="chevron-left"
          class="size-4"
        />
      </UiIconButton>
      <UiIconButton
        aria-label="Next day"
        title="Next day"
        variant="secondary"
        :aria-disabled="index >= days.length - 1"
        @click="changeDay(1)"
      >
        <UiIcon
          name="chevron-right"
          class="size-4"
        />
      </UiIconButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.daily-header { width: min(780px, calc(100vw - 100px)); display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; align-items: center; }
.daily-table { font-variant-numeric: tabular-nums; width: 100%; font-size: 13px; text-align: right; }
.daily-table :is(th, td) { padding: 13px 10px; border-bottom: 1px solid var(--line); }
.daily-table th { font-weight: 540; }
.daily-table thead th { text-wrap: balance; position: sticky; top: -22px; z-index: 1; background: var(--soft); color: var(--muted); }
.daily-table :is(th:first-child, .no-records) { text-align: left; white-space: nowrap; }
.daily-table .hit { color: var(--accent); background: var(--accent-bg); }
.daily-table small { display: none; }
.daily-denominator { display: block; font-size: 11px; }
.daily-record { display: grid; gap: 16px; }
.daily-record dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 10px 16px; }
.daily-record dl:last-of-type { border-top: 1px solid var(--line); padding-top: 16px; }
.daily-record dt, .daily-record small { color: var(--muted); }
.daily-record dd { text-align: right; font-weight: 540; }
.daily-record small { display: block; font-weight: 450; }
@media (max-width: 755px) {
  .daily-table, .daily-table tbody { display: block; }
  .daily-table thead { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
  .daily-table tbody tr { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 13px 8px; border-bottom: 1px solid var(--line); padding: 15px 0; }
  .daily-table.token-data tbody tr { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .daily-table tr:first-child { padding-top: 0; }
  .daily-table th[scope=row], .daily-table .no-records { grid-column: 1 / -1; }
  .daily-table :is(th, td) { border: none; text-align: left; padding: 0; min-width: 0; font-size: 14px; }
  .daily-table th[scope=row] { font-weight: 590; }
  .daily-table td.hit { color: var(--accent); font-weight: 610; background: transparent; }
  .daily-table small { display: block; font-size: 12px; font-weight: 460; color: var(--muted); margin-bottom: 4px; }
}
@media (max-width: 390px) {
  .daily-table tbody tr { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .daily-table.token-data td { font-size: 13px; }
  .daily-record dl { grid-template-columns: 1fr 1fr; gap: 10px; font-size: 13px; }
}
</style>
