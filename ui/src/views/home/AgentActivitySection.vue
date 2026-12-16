<script setup lang="ts">
import { computed, nextTick, onBeforeUpdate, ref } from 'vue'
import { UiFormField, UiInput, UiSelect, UiSkeleton } from '@/components/ui'
import { canFocusControl, modalRoot } from '@/components/ui/overlayStack'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { deliveryMetrics } from '@/lib/deliveryTrends'
import type { AgentStats, AgentStatsFilters, UsageField } from '@/lib/agentActivity'
import AgentActivityChart from './AgentActivityChart.vue'
import DeliveryTrendChart from './DeliveryTrendChart.vue'
import UsageDaily from './UsageDaily.vue'
import UsageRanking from './UsageRanking.vue'
import UsageStatus from './UsageStatus.vue'
import { validUsageRange } from './useAgentStats'
import { periodOptions, periodStart, periodValue, rangeLabel, usageNotes } from './usageViewModel'

const props = defineProps<{ summary: AgentStats | null; loading: boolean; error: string | null; filters: AgentStatsFilters; global?: boolean }>()
const emit = defineEmits<{ filters: [value: Partial<AgentStatsFilters>]; retry: [] }>()
const section = ref<HTMLElement>()
const heading = ref<HTMLElement>()
const dates = ref<HTMLElement>()
const daily = ref<InstanceType<typeof UsageDaily>>()
const ranking = ref<InstanceType<typeof UsageRanking>>()
const tokenField = ref<UsageField>('total')
const range = computed(() => rangeLabel(props.filters.start_date, props.filters.end_date))
const notes = computed(() => props.summary ? usageNotes(props.summary) : [])

// Revoking a read retires the inspector and its opener in the same render.
// Give normal overlay restoration priority whenever the opener survives.
onBeforeUpdate(() => {
  const active = document.activeElement
  const inspecting = daily.value?.open || ranking.value?.open
  if (!active || !(section.value?.contains(active) || (inspecting && modalRoot()?.contains(active)))) return
  void nextTick(() => {
    if (active.isConnected || document.activeElement !== document.body) return
    const target = section.value?.querySelector<HTMLButtonElement>('.usage-status button:enabled') ?? heading.value
    if (target && canFocusControl(target)) target.focus()
  })
})

const period = computed(() => periodValue(props.filters.start_date, props.filters.end_date))
const options = computed(() => periodOptions(props.filters.end_date))
const periodRevision = ref(0)
function setPeriod(value: string | number | null): void {
  if (!value) return
  if (value === 'custom') {
    void nextTick(() => {
      const from = dates.value?.querySelector<HTMLInputElement>('input')
      from?.focus()
      from?.select()
    })
    return
  }
  const start = periodStart(props.filters.end_date, String(value))
  if (!start) return
  periodRevision.value++
  emit('filters', { start_date: start })
}
function setDate(field: 'start_date' | 'end_date', value: string | number | null): void { emit('filters', { [field]: String(value ?? '') }) }
</script>

<template>
  <section
    ref="section"
    aria-label="Agent activity"
    :aria-busy="loading"
    class="agent-activity"
  >
    <div class="agent-activity__header">
      <div class="agent-activity__heading">
        <h2
          ref="heading"
          tabindex="-1"
          class="focus-ring"
        >
          Usage
        </h2>
        <p>Recorded automated work</p>
      </div>
      <slot name="scope" />
      <div
        ref="dates"
        class="agent-activity__dates"
        role="group"
        aria-label="Agent usage date range"
      >
        <UiFormField label="Period">
          <UiSelect
            :model-value="period"
            :options="options"
            :disabled="!filters.end_date"
            @update:model-value="setPeriod"
          />
        </UiFormField>
        <UiFormField label="From">
          <UiInput
            :key="periodRevision"
            type="date"
            :model-value="filters.start_date"
            @change="setDate('start_date', $event)"
          />
        </UiFormField>
        <UiFormField label="Through">
          <UiInput
            :key="periodRevision"
            type="date"
            :model-value="filters.end_date"
            @change="setDate('end_date', $event)"
          />
        </UiFormField>
      </div>
    </div>
    <template v-if="summary">
      <div
        class="agent-activity__trends"
        role="group"
        aria-label="Delivery trends"
      >
        <DeliveryTrendChart
          v-for="metric in deliveryMetrics"
          :key="metric.key"
          :metric="metric"
          :totals="summary.delivery_trends.totals"
          :days="summary.delivery_trends.daily"
          @inspect="daily?.showTable(metric.key)"
          @quality="daily?.showQuality()"
        />
      </div>
      <div class="agent-activity__analysis">
        <AgentActivityChart
          v-model:field="tokenField"
          :days="summary.daily"
          :totals="summary.totals"
          :range="range"
          :timezone="filters.timezone"
          @table="daily?.showTable()"
          @inspect="daily?.showDay($event)"
        />
        <UsageRanking
          ref="ranking"
          :summary="summary"
          :range="range"
          :requested="filters.group_by"
          :field="tokenField"
          :global="global"
          :loading="loading"
          :error="error"
          @group="emit('filters', { group_by: $event })"
          @retry="emit('retry')"
        />
      </div>
      <UsageDaily
        ref="daily"
        :summary="summary"
        :range="range"
        :loading="loading"
        :error="error"
        @retry="emit('retry')"
      />
    </template>
    <div
      v-else-if="loading && !error"
      aria-label="Loading Agent activity"
      class="usage-loading"
    >
      <div class="agent-activity__trends">
        <div
          v-for="metric in deliveryMetrics"
          :key="metric.key"
          class="trend-placeholder"
        >
          <UiSkeleton width="80%" />
          <UiSkeleton
            width="52%"
            height="25px"
          />
          <UiSkeleton width="65%" />
          <UiSkeleton
            shape="block"
            height="43px"
          />
          <UiSkeleton width="90%" />
        </div>
      </div>
      <div class="agent-activity__analysis">
        <div
          v-for="part in 2"
          :key="part"
          class="analysis-placeholder"
        >
          <UiSkeleton
            width="38%"
            height="39px"
          />
          <div
            v-if="part === 1"
            class="token-placeholders"
          >
            <UiSkeleton
              v-for="slot in 4"
              :key="slot"
              shape="block"
              height="var(--control-height)"
            />
          </div>
          <UiSkeleton
            v-if="part === 1"
            shape="block"
            height="230px"
          />
          <template v-else>
            <div
              v-for="row in 4"
              :key="row"
              class="flex gap-3 items-center"
            >
              <UiSkeleton
                shape="circle"
                width="39px"
                height="39px"
              />
              <UiSkeleton
                :lines="2"
                class="flex-1"
              />
            </div>
          </template>
        </div>
      </div>
    </div>
    <div
      class="usage-note"
      :class="{ 'usage-failure': error && !summary }"
    >
      <span v-if="summary">Automated work · {{ filters.timezone }} · Updated {{ formatAbsoluteDateTime(summary.as_of) }}</span>
      <UsageStatus
        :error="error"
        :loading="loading"
        :retained="!!summary"
        :grouping="summary?.group_by !== filters.group_by"
        :invalid="!validUsageRange(filters)"
        @retry="emit('retry')"
      />
    </div>
    <p
      v-if="notes.length"
      class="usage-coverage"
    >
      {{ notes.join(' ') }}
    </p>
  </section>
</template>

<style scoped>
.agent-activity {
  container: usage / inline-size;
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: var(--space);
  margin-block: 15px 6px;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}
.agent-activity__header { display: flex; flex-wrap: wrap; align-items: start; gap: 10px; }
.agent-activity__heading { margin-right: auto; align-self: center; }
h2 { font-size: 28px; font-weight: 560; letter-spacing: -.034em; line-height: 1.2; }
.agent-activity__heading p { font-size: 14px; color: var(--muted); margin-top: 4px; }
.agent-activity__dates { display: grid; grid-template-columns: 153px 149px 149px; gap: 10px; }
.agent-activity__header :deep(.usage-scope) { display: flex; flex-direction: column; gap: 6px; }
.agent-activity__header :deep(.usage-scope > span), .agent-activity__dates :deep(label) { color: var(--muted); font-size: 12px; margin-left: 7px; font-weight: 500; }
.agent-activity__dates :deep(:is(.ui-select__button, .ui-input)) { min-height: 41px; border-radius: 12px; }
.agent-activity__dates :deep(.border-default:not(:hover, :focus-within)) { border-color: transparent; }
.agent-activity__header :deep(.ui-segmented-control) { background: var(--panel); min-height: 41px; padding: 4px; gap: 1px; }
.agent-activity__header :deep(.ui-segmented-control button) { color: var(--muted); font-weight: 460; font-size: 12.5px; padding-inline: 12px; min-height: 33px; justify-content: center; }
.agent-activity__header :deep(.ui-segmented-control button[aria-selected=true]) { background: var(--active-ink); color: var(--nav-ink); }
.agent-activity__trends { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: clamp(10px, .84vw, 17px); }
.agent-activity__analysis { display: grid; grid-template-columns: minmax(0, 1.56fr) minmax(415px, 1fr); gap: var(--space); }
.usage-loading { display: contents; }
.trend-placeholder, .analysis-placeholder { display: flex; flex-direction: column; justify-content: space-between; min-width: 0; padding: var(--inset); gap: 10px; border-radius: var(--radius); background: var(--panel); }
.trend-placeholder { min-height: 188px; }
.analysis-placeholder { min-height: 392px; gap: 13px; }
.token-placeholders { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 7px; --control-height: 58px; }
.usage-note { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 4px 10px; margin-top: calc(6px - var(--space)); min-height: 32px; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.usage-failure { margin: 0; border-radius: var(--radius); padding: var(--inset); background: var(--panel); }
.usage-coverage { color: var(--muted); font-size: 12px; margin-top: calc(3px - var(--space)); }
@container usage (max-width: 1230px) {
  .agent-activity__analysis { grid-template-columns: minmax(0, 1.45fr) minmax(385px, 1fr); }
  .agent-activity__header :deep(.ui-segmented-control button) { padding-inline: 10px; font-size: 12px; }
}
@container usage (max-width: 1020px) {
  .agent-activity__analysis { grid-template-columns: minmax(0, 1.35fr) minmax(365px, 1fr); }
  .agent-activity__header { gap: 7px; }
  .agent-activity__dates { grid-template-columns: 153px 138px 138px; gap: 7px; }
  .agent-activity__header :deep(.ui-segmented-control button) { padding-inline: 8px; }
  .agent-activity__heading p { font-size: 13px; }
}
@container usage (max-width: 894px) {
  .agent-activity__trends { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space); }
  .agent-activity__analysis { grid-template-columns: minmax(0, 1fr); }
  .usage-note { align-items: start; flex-direction: column; justify-content: start; min-height: 56px; }
  .analysis-placeholder { min-height: 350px; }
  .analysis-placeholder:last-child { min-height: 388px; }
  .token-placeholders { --control-height: 38px; }
}
@container usage (max-width: 835px) {
  .agent-activity__header { justify-content: space-between; }
  .agent-activity__heading { width: 100%; }
}
@media (max-width: 760px) {
  .agent-activity__dates { width: 100%; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .agent-activity__dates > :first-child { grid-column: 1 / -1; }
  .agent-activity__header :deep(.usage-scope) { width: 100%; }
  .agent-activity__header :deep(.ui-segmented-control button) { flex: 1; min-height: 36px; }
  h2 { font-size: 24px; }
  .agent-activity__trends { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .analysis-placeholder:last-child { min-height: 396px; }
  .token-placeholders { --control-height: 54px; gap: 4px; }
  .usage-note { min-height: 84px; }
}
@container usage (max-width: 370px) {
  .trend-placeholder { min-height: 176px; padding: 12px; }
  .token-placeholders { grid-template-columns: repeat(2, minmax(0, 1fr)); --control-height: 36px; }
}
</style>
