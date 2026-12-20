<script setup lang="ts">
import { computed } from 'vue'
import { storeToRefs } from 'pinia'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiIconButton, UiLoadingState, UiMetricCard } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { formatPercent, formatUsd } from '@/lib/stackos/format'
import { INTEGRATION_KINDS, useCostsStore } from '@/stores/costs'
import SpendHistory from './SpendHistory.vue'
import SpendVendors from './SpendVendors.vue'

const store = useCostsStore()
const { projectId } = useProjectRouteScope()
const { cost, budgets, month, loading, costLoading, budgetsLoading, budgetsLoaded,
  costError, budgetsError, costAt, budgetsAt } = storeToRefs(store)
const period = computed(() => month.value ? new Date(month.value + '-01T00:00:00Z')
  .toLocaleDateString(undefined, { timeZone: 'UTC', month: 'long', year: 'numeric' }) : '')
const cap = computed(() => budgets.value.reduce((sum, row) => sum + row.monthly_budget_usd, 0))
const calls = computed(() => budgets.value.reduce((sum, row) => sum + row.current_month_calls, 0))
const usage = computed(() => cost.value && cap.value > 0 ? cost.value.total_usd / cap.value * 100 : null)
const remaining = computed(() => cost.value && cap.value > 0 ? cap.value - cost.value.total_usd : null)
const { refresh } = useProjectScopedLoader({
  projectId,
  load: ({ projectId }) => Promise.all([store.refreshCost(projectId), store.refreshBudgets(projectId), store.refreshHistory(projectId)]),
  onScopeExit: () => store.reset(),
})
function retry() {
  if (costError.value) void store.refreshCost(projectId.value)
  if (budgetsError.value) void store.refreshBudgets(projectId.value)
}
</script>

<template>
  <ProjectPageHeader
    :project-id="projectId"
    title="Spend"
    :description="'Integration costs and budget limits for ' + period + '.'"
    show-project-status
  >
    <template #actions>
      <UiIconButton
        icon-left="refresh"
        aria-label="Refresh spend"
        title="Refresh spend"
        :loading="loading"
        @click="refresh"
      />
    </template>
  </ProjectPageHeader>
  <div class="spend">
    <div class="spend-layout">
      <section
        class="snapshot"
        aria-label="Monthly budget"
      >
        <div class="snapshot-heading">
          <h2 class="t-h2">
            Monthly budget
          </h2>
          <span>{{ month }} · USD</span>
        </div>
        <div
          role="status"
          class="snapshot-status"
        >
          <UiLoadingState
            v-if="costLoading || budgetsLoading"
            inline
            size="sm"
            :label="cost || budgetsLoaded ? 'Refreshing Spend…' : 'Loading Spend…'"
          />
          <template v-else-if="costError || budgetsError">
            <details class="min-w-0 flex-1">
              <summary class="focus-ring min-h-6 cursor-pointer text-warning-fg">
                Spend reads need refresh
              </summary>
              <p v-if="costError">
                {{ costError }} {{ costAt ? 'Showing last accepted spend from ' + new Date(costAt).toLocaleString() + '.' : 'Current spend is unavailable.' }}
              </p>
              <p v-if="budgetsError">
                {{ budgetsError }} {{ budgetsAt ? 'Showing last accepted budgets and calls from ' + new Date(budgetsAt).toLocaleString() + '.' : 'Budgets and calls are unavailable.' }}
              </p>
            </details>
            <UiButton
              size="sm"
              @click="retry"
            >
              Retry
            </UiButton>
          </template>
        </div>
        <div class="totals">
          <UiMetricCard
            label="Current month"
            :value="cost ? formatUsd(cost.total_usd) : '—'"
            :hint="cost || costLoading ? period : 'Unavailable'"
            density="compact"
            :loading="costLoading && !cost"
          />
          <UiMetricCard
            label="Budget cap"
            :value="budgetsLoaded ? formatUsd(cap) : '—'"
            :hint="usage != null ? formatPercent(usage, 1) + ' used' : budgetsError && !budgetsLoaded ? 'Unavailable' : 'Monthly limits'"
            density="compact"
            :loading="budgetsLoading && !budgetsLoaded"
          />
          <UiMetricCard
            label="Tracked calls"
            :value="budgetsLoaded ? calls.toLocaleString() : '—'"
            :hint="budgetsError && !budgetsLoaded ? 'Unavailable' : 'Across capped vendors'"
            density="compact"
            :loading="budgetsLoading && !budgetsLoaded"
          />
          <UiMetricCard
            label="Configured caps"
            :value="budgetsLoaded ? budgets.length : '—'"
            :hint="INTEGRATION_KINDS.length + ' vendors available'"
            density="compact"
            :loading="budgetsLoading && !budgetsLoaded"
          />
        </div>
        <div class="budget-total">
          <template v-if="usage != null && remaining != null && cost">
            <div
              class="track"
              aria-hidden="true"
            >
              <span :style="{ width: Math.min(100, usage) + '%' }" />
            </div>
            <div class="balance">
              <span>{{ formatUsd(cost.total_usd) }} spent</span>
              <span>{{ formatUsd(Math.abs(remaining)) }} {{ remaining < 0 ? 'over cap' : 'remaining' }}</span>
            </div>
          </template>
          <span v-else-if="!costLoading && !budgetsLoading && cost?.total_usd === 0">No spend recorded yet.</span>
          <span v-else-if="!costLoading && !budgetsLoading && budgetsLoaded && !budgets.length">No budget caps</span>
        </div>
      </section>
      <SpendHistory @retry="store.refreshHistory(projectId)" />
      <SpendVendors @retry="retry" />
    </div>
  </div>
</template>

<style scoped>
.spend { container-type: inline-size; }
.spend-layout { display: grid; grid-template-columns: minmax(362px, .8fr) minmax(0, 1.2fr); gap: var(--space); }
.snapshot { padding: var(--inset); display: flex; flex-direction: column; background: var(--panel); border-radius: var(--radius); overflow-wrap: anywhere; }
.snapshot-heading, .snapshot-status, .balance { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.snapshot-heading { min-height: 34px; }
.snapshot-heading h2 { font-size: 19px; font-weight: 550; }
.snapshot-heading span { color: var(--muted); }
.snapshot-status { min-height: 26px; font-size: 13px; color: var(--muted); }
.totals { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; flex: 1; }
.totals .ui-metric-card { display: flex; flex-direction: column; justify-content: center; padding: 13px 15px; background: var(--soft); border-radius: 15px; }
.totals .ui-metric-card :deep(p:first-child) { padding-right: 0; }
.totals .ui-metric-card :deep(.font-semibold) { font-size: 24px; line-height: 1.32; font-weight: 530; letter-spacing: -.025em; }
.totals .ui-metric-card :deep(div) { min-height: 32px; }
.totals .ui-metric-card :deep(.mt-2) { margin-top: 4px; min-height: 32px; }
.budget-total { margin-top: 14px; min-height: 38px; font-size: 13px; font-variant-numeric: tabular-nums; }
.track { height: 11px; border-radius: 6px; background: repeating-linear-gradient(-55deg, var(--line) 0 2px, transparent 2px 5px), var(--soft); margin-bottom: 7px; }
.track span { display: block; height: 100%; border-radius: inherit; background: var(--orange); }
@container (max-width: 780px) {
  .spend-layout { grid-template-columns: minmax(0, 1fr); }
  .totals { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@container (max-width: 660px) {
  .totals { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .totals .ui-metric-card { padding: 12px; }
  .totals .ui-metric-card :deep(.font-semibold) { font-size: 21px; }
}
@container (max-width: 340px) {
  .totals .ui-metric-card { padding: 10px; }
  .totals .ui-metric-card :deep(.font-semibold) { font-size: 18px; }
  .totals .ui-metric-card :deep(p:first-child) { min-height: 38px; }
}
</style>
