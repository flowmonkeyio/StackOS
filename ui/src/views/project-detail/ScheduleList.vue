<script setup lang="ts">
import { UiButton, UiEmptyState, UiIcon, UiInput, UiLoadingState, UiSelect, UiSkeleton } from '@/components/ui'

const props = defineProps<{
  history?: boolean
  count: number
  total: number
  options: { value: string; label: string }[]
  acceptedAt: number | null
  loading: boolean
  error: string | null
}>()
const search = defineModel<string>('search', { required: true })
const status = defineModel<string>('status', { required: true })
const emit = defineEmits<{ retry: []; clear: [] }>()
const searchLabel = props.history ? 'Search runs' : 'Search automations'
</script>

<template>
  <section
    class="schedule-list"
    :aria-label="history ? 'Run history' : 'Schedules'"
  >
    <div class="schedule-tools">
      <h2 class="t-h2">
        {{ history ? 'Run history' : 'Schedules' }}
        <span
          v-if="acceptedAt != null"
          class="ml-1 text-sm font-normal tabular-nums text-fg-muted"
        >{{ count }}</span>
      </h2>
      <div class="schedule-filters">
        <UiInput
          v-model="search"
          type="search"
          :aria-label="searchLabel"
          :placeholder="searchLabel"
        >
          <template #prefix>
            <UiIcon name="search" />
          </template>
        </UiInput>
        <UiSelect
          v-model="status"
          :aria-label="history ? 'Filter run status' : 'Filter automations'"
          :options="options"
        />
      </div>
    </div>
    <slot name="scope" />
    <div
      v-if="acceptedAt != null || error"
      class="schedule-freshness"
      role="status"
    >
      <UiLoadingState
        v-if="loading"
        inline
        size="sm"
        :label="history ? 'Refreshing runs…' : 'Refreshing automations…'"
      />
      <template v-else-if="error">
        <div class="min-w-0 flex-1 text-warning-fg">
          <span v-if="acceptedAt != null">Showing the last accepted data from {{ new Date(acceptedAt).toLocaleString() }}. </span>
          <span v-else>{{ history ? 'Run history unavailable. Refresh to retry.' : 'Automation list unavailable. Refresh to retry.' }} </span>
          {{ error }}
        </div>
        <UiButton
          size="sm"
          @click="emit('retry')"
        >
          Retry
        </UiButton>
      </template>
    </div>
    <div :aria-busy="loading">
      <UiLoadingState
        v-if="acceptedAt == null && loading"
        :label="history ? 'Loading runs…' : 'Loading automations…'"
      >
        <div
          v-for="n in 4"
          :key="n"
          class="grid grid-cols-[1.7fr_1fr_1fr] items-center gap-5 py-4"
        >
          <UiSkeleton :lines="2" />
          <UiSkeleton width="80%" />
          <UiSkeleton width="54%" />
        </div>
      </UiLoadingState>
      <slot v-else-if="count" />
      <UiEmptyState
        v-else-if="acceptedAt != null && total"
        icon="search"
        :title="history ? 'No matching runs in loaded history.' : 'No matching automations'"
        description="Try another search or clear the status filter."
      >
        <template #actions>
          <UiButton @click="emit('clear')">
            Clear filters
          </UiButton>
        </template>
      </UiEmptyState>
      <UiEmptyState
        v-else-if="acceptedAt != null"
        icon="clock"
        :title="history ? 'No runs yet' : 'No automations yet'"
        :description="history ? 'The first scheduled request will appear here.' : 'Save a prompt or workflow to run on a schedule.'"
      />
    </div>
    <slot name="footer" />
  </section>
</template>

<style scoped>
.schedule-list {
  container-type: inline-size;
  min-width: 0;
  background: var(--panel);
  border-radius: var(--radius);
  overflow-wrap: anywhere;
}
.schedule-tools,
.schedule-freshness {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: var(--inset) var(--inset) 0;
}
.schedule-tools h2 { font-size: 19px; font-weight: 550; }
.schedule-freshness { padding-top: 0; min-height: 28px; font-size: 13px; }
.schedule-filters { display: grid; grid-template-columns: minmax(0, 235px) 160px; gap: 10px; }
.schedule-list :deep(table) {
  table-layout: fixed;
  width: 100%;
  text-align: left;
  font-variant-numeric: tabular-nums;
}
.schedule-list :deep(th) { background: var(--soft); color: var(--muted); font-weight: 480; font-size: 13px; padding: 12px 10px; }
.schedule-list :deep(td) { padding: 18px 10px; line-height: 1.45; border-top: 1px solid var(--line); }
.schedule-list :deep(tr > :first-child) { padding-left: var(--inset); }
.schedule-list :deep(tr > :last-child) { padding-right: var(--inset); }
.schedule-list :deep(td small) { display: block; font-size: 12px; margin-top: 3px; color: var(--muted); }
.schedule-list :deep(.schedule-name) { display: flex; align-items: center; text-align: left; gap: 11px; min-height: 42px; max-width: 100%; border-radius: 8px; cursor: pointer; }
.schedule-list :deep(.schedule-name strong) { font-weight: 590; }
.schedule-list :deep(.schedule-name:hover strong) { color: var(--accent); }
.schedule-list :deep(tbody tr:hover) { background: var(--hover); }
@container (max-width: 835px) {
  .schedule-list :deep(table), .schedule-list :deep(tbody) { display: block; }
  .schedule-list :deep(thead) { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .schedule-list :deep(tbody tr) {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
    position: relative;
    padding: 16px var(--inset);
    border-top: 1px solid var(--line);
  }
  .schedule-list :deep(tbody tr > td) { display: block; min-width: 0; width: 100%; border: none; padding: 0; }
  .schedule-list :deep(td[data-title]::before) { content: attr(data-title); display: block; color: var(--muted); font-size: 12px; margin-bottom: 3px; }
  .schedule-list :deep(.identity), .schedule-list :deep(.usage-cell) { grid-column: 1 / -1; }
  .schedule-list :deep(.identity .schedule-name) { max-width: calc(100% - 58px); }
  .schedule-list :deep(tbody tr > td.schedule-actions) { width: auto; position: absolute; top: 16px; right: var(--inset); }
}
@container (max-width: 610px) {
  .schedule-filters { width: 100%; grid-template-columns: minmax(0, 1fr) 146px; }
}
@container (max-width: 500px) {
  .schedule-list :deep(tbody tr) { grid-template-columns: minmax(0, 1fr); }
}
@container (max-width: 395px) {
  .schedule-filters { grid-template-columns: minmax(0, 1fr); }
}
</style>
