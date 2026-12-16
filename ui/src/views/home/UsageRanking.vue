<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiFormField, UiIcon, UiInput, UiSidePanel } from '@/components/ui'
import { formatUsage, usageValue, type ActivityGroup, type AgentStats, type UsageField } from '@/lib/agentActivity'
import { tokenOptions, usageGroups, usageRanks } from './usageViewModel'
import UsageStatus from './UsageStatus.vue'
import UsageSwitch from './UsageSwitch.vue'

const props = defineProps<{
  summary: AgentStats
  global: boolean
  field: UsageField
  range: string
  loading: boolean
  error: string | null
  requested: ActivityGroup
}>()
defineEmits<{ group: [value: ActivityGroup]; retry: [] }>()
const open = ref(false)
defineExpose({ open })
const highlight = ref('')
const search = ref('')
const rows = computed(() => usageRanks(props.summary, props.field, props.global))
const metric = computed(() => tokenOptions.find(item => item.key === props.field)!.label)
const total = computed(() => usageValue(props.summary.totals, props.field))
const group = computed(() => usageGroups.find(item => item.key === props.summary.group_by)!.label)
const results = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return rows.value.filter(row => row.label.toLocaleLowerCase().includes(query))
})

function show(key = '') {
  highlight.value = key
  search.value = ''
  open.value = true
}
</script>

<template>
  <article
    class="agent-activity__breakdown"
    aria-label="Agent activity breakdown"
  >
    <header>
      <h3>Usage by</h3>
      <UsageSwitch
        label="Group agent usage"
        :options="usageGroups"
        :value="summary.group_by"
        @change="$emit('group', $event)"
      />
    </header>
    <div
      v-if="rows.length"
      class="rank-list"
      role="group"
      :aria-label="`Usage by ${summary.group_by}`"
    >
      <button
        v-for="(row, index) in rows.slice(0, 4)"
        :key="row.key"
        type="button"
        class="agent-activity__row focus-ring"
        :title="`${row.label}. ${row.detail}`"
        :aria-description="row.detail"
        aria-haspopup="dialog"
        @click="show(row.key)"
      >
        <span
          class="agent-activity__swatch"
          :style="{ color: `var(--${['chart-ink', 'teal', 'token-output', 'accent'][index]})` }"
          aria-hidden="true"
        >
          <img
            v-if="row.logo"
            :src="row.logo"
            width="25"
            height="25"
            alt=""
          >
          <UiIcon
            v-else
            name="question"
            class="size-6"
          />
        </span>
        <span class="flex-1 min-w-0">
          <span class="rank-facts">
            <span class="rank-name">{{ row.label }}</span>
            <span class="rank-num">
              <strong class="agent-activity__row-value">{{ formatUsage(row.value) }}</strong>
              <span>{{ row.percent }}</span>
            </span>
          </span>
          <span
            class="rank-track"
            aria-hidden="true"
          >
            <i
              v-if="row.share"
              :style="{ width: row.share + '%' }"
            />
          </span>
        </span>
      </button>
    </div>
    <p
      v-else
      class="rank-list rank-empty"
    >
      No recorded usage in this date range.
    </p>
    <footer>
      <span :title="formatUsage(total, false)">{{ metric }} tokens · {{ formatUsage(total) }}</span>
      <UiButton
        variant="link"
        icon-right="arrow-up-right"
        aria-haspopup="dialog"
        @click="show()"
      >
        Breakdown
      </UiButton>
    </footer>
  </article>
  <UiSidePanel
    v-model="open"
    title="Token breakdown"
    :description="`${range} · ${metric} tokens`"
    size="lg"
  >
    <template #header="{ titleId, descriptionId }">
      <div class="breakdown-heading">
        <h2
          :id="titleId"
          class="ui-sidepanel__title"
        >
          Token breakdown
        </h2>
        <p
          :id="descriptionId"
          class="text-[13px] text-fg-muted"
        >
          {{ range }} · {{ metric }} tokens
        </p>
        <div class="breakdown-filters">
          <UsageSwitch
            label="Group agent usage"
            :options="usageGroups"
            :value="summary.group_by"
            @change="$emit('group', $event)"
          />
          <strong :title="formatUsage(total, false)">{{ formatUsage(total) }}</strong>
        </div>
        <UiFormField
          label="Filter results"
          hide-label
        >
          <UiInput
            v-model="search"
            type="search"
            placeholder="Filter results"
            clearable
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="size-4"
              />
            </template>
          </UiInput>
        </UiFormField>
        <UsageStatus
          :loading="loading"
          :error="error"
          :grouping="requested !== summary.group_by"
          retained
          @retry="$emit('retry')"
        />
      </div>
    </template>
    <table
      v-if="results.length"
      aria-label="Token breakdown"
      class="breakdown-table"
    >
      <thead>
        <tr>
          <th scope="col">
            {{ group }}
          </th>
          <th scope="col">
            Tokens
          </th>
          <th scope="col">
            Share
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in results"
          :key="row.key"
          :class="{ hit: highlight === row.key }"
        >
          <th scope="row">
            {{ row.label }}
          </th>
          <td
            :title="row.detail"
            :aria-label="row.detail"
          >
            {{ formatUsage(row.value, false) }}
          </td>
          <td>{{ row.percent }}</td>
        </tr>
      </tbody>
    </table>
    <div
      v-else
      class="flex flex-col items-center gap-3 py-6"
      role="status"
    >
      <p>{{ rows.length ? 'No matching usage' : 'No recorded usage in this date range.' }}</p>
      <UiButton
        v-if="search"
        @click="search = ''"
      >
        Clear search
      </UiButton>
    </div>
    <template #footer="{ close }">
      <UiButton @click="close">
        Close
      </UiButton>
    </template>
  </UiSidePanel>
</template>

<style scoped>
.agent-activity__breakdown { min-width: 0; display: flex; flex-direction: column; gap: 16px; min-height: 382px; padding: var(--inset); background: var(--panel); border-radius: var(--radius); }
header, footer, .rank-facts, .breakdown-filters { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
header { flex-wrap: wrap; min-height: 39px; }
footer { font-size: 12px; color: var(--muted); }
footer button { flex: none; }
h3 { font-size: 20px; font-weight: 560; letter-spacing: -.022em; line-height: 1.3; }
.rank-list { flex: 1; display: grid; grid-template-rows: repeat(4, minmax(65px, 1fr)); background: var(--soft); border-radius: 16px; padding: 4px 15px; min-width: 0; }
.rank-empty { display: grid; grid-template-rows: none; place-items: center; font-size: 13px; color: var(--muted); min-height: 268px; }
.agent-activity__row { display: flex; align-items: center; gap: 12px; max-width: 100%; min-width: 0; text-align: left; cursor: pointer; font-weight: 465; font-size: 14px; line-height: 1.33; }
.agent-activity__row + .agent-activity__row { border-top: 1px solid var(--line); }
.agent-activity__swatch { width: 39px; height: 39px; display: grid; place-items: center; flex: none; border-radius: 50%; background: var(--panel); }
.agent-activity__swatch img { max-height: 25px; object-fit: contain; }
.rank-name { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.agent-activity__row:hover .rank-name { text-decoration: underline; text-underline-offset: 4px; }
.rank-num { display: flex; gap: 10px; flex: none; align-items: baseline; font-size: 14px; }
.rank-num > strong { font-weight: 560; }
.rank-num > span { color: var(--muted); font-size: 12px; min-width: 44px; text-align: right; }
.rank-track { display: block; height: 9px; background: repeating-linear-gradient(120deg,var(--line-strong) 0 1px,transparent 1px 4.5px),var(--hover); margin-top: 9px; overflow: hidden; border-radius: 6px; }
.rank-track i { display: block; background: var(--chart-ink); height: 100%; border-radius: inherit; min-width: 1px; }
.agent-activity__row:first-child .rank-track i { background: var(--chart-red); }
.breakdown-heading { width: min(530px, calc(100vw - 85px)); }
.breakdown-filters { flex-wrap: wrap; margin: 16px 0 10px; }
.breakdown-table { width: 100%; text-align: right; font-variant-numeric: tabular-nums; }
.breakdown-table :is(th, td) { padding: 13px 10px; border-bottom: 1px solid var(--line); }
.breakdown-table td { white-space: nowrap; }
.breakdown-table th { font-weight: 500; text-align: left; }
.breakdown-table thead th { color: var(--muted); background: var(--soft); position: sticky; top: -22px; }
.breakdown-table thead th:not(:first-child) { text-align: right; }
.hit { background: var(--accent-bg); color: var(--accent); }
@container usage (max-width: 1230px) {
  .agent-activity__breakdown { gap: 13px; }
  h3 { font-size: 18px; }
  .agent-activity__row { gap: 9px; font-size: 13.5px; }
  .rank-list { padding-inline: 12px; }
}
@container usage (max-width: 894px) {
  .agent-activity__breakdown { min-height: 350px; }
}
@media (max-width: 760px) {
  .agent-activity__swatch { display: none; }
  .rank-num { font-size: 13px; gap: 5px; }
  .rank-num > span { min-width: 34px; }
}
@media (max-width: 560px) {
  .breakdown-table :is(th, td) { font-size: 13px; padding: 12px 6px; }
  .breakdown-table thead th { top: -16px; }
}
@media (max-width: 390px) {
  .breakdown-table, .breakdown-table tbody { display: block; }
  .breakdown-table thead { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
  .breakdown-table tr { display: grid; grid-template-columns: 1fr auto; align-items: center; padding: 10px 0; border-bottom: 1px solid var(--line); }
  .breakdown-table :is(th, td) { padding: 3px 5px; border: 0; text-align: left; }
  .breakdown-table th { grid-column: 1 / -1; color: var(--muted); }
}
</style>
