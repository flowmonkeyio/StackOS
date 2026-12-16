<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, toRef } from 'vue'
import { ProjectPageHeader } from '@/components/domain'
import { UiButton, UiConfirmDialog, UiIcon, UiIconButton, UiPageHeader, UiSegmentedControl, UiSkeleton } from '@/components/ui'
import { isDesktopShell } from '@/lib/desktop'
import type { AgentStatsFilters } from '@/lib/agentActivity'
import { formatDeliveryValue } from '@/lib/deliveryTrends'
import ActiveTaskList from './ActiveTaskList.vue'
import DeliveryCapacityControl from './DeliveryCapacityControl.vue'
import HomeAgentHostStatus from './HomeAgentHostStatus.vue'
import HomeSystemStatusCard from './HomeSystemStatusCard.vue'
import DeliveryActivity from './DeliveryActivity.vue'
import ReportingPeriod from './ReportingPeriod.vue'
import { useHomeAgentHostStatuses } from './useHomeAgentHostStatuses'
import { useHomeSystemStatus } from './useHomeSystemStatus'
import { useHomeSubscriptions } from './useHomeSubscriptions'
import AgentActivitySection from './AgentActivitySection.vue'
import { useAgentStats } from './useAgentStats'
import { periodValue, rangeLabel } from './usageViewModel'

const props = defineProps<{
  projectId?: number
  projectName?: string
  refreshScope: () => Promise<unknown>
}>()
const isShell = isDesktopShell()
const repairOpen = ref(false)
const activeTasks = ref<InstanceType<typeof ActiveTaskList>>()
const capacityControl = ref<InstanceType<typeof DeliveryCapacityControl>>()
const period = ref<InstanceType<typeof ReportingPeriod>>()
const usage = ref<HTMLElement>()
const agents = useAgentStats(props.projectId == null ? undefined : toRef(() => props.projectId!))
const { summary, loading, error, filters } = agents
const review = computed(() => summary.value?.delivery_trends.totals.first_review_acceptance)
const usageVisibility = ref('active')
const scopes = [{ key: 'active', label: 'Active' }, { key: 'archived', label: 'Archived' }, { key: 'all', label: 'All' }]
function setUsageVisibility(value: string | number, dates?: Partial<AgentStatsFilters>): void {
  usageVisibility.value = String(value)
  void agents.setVisibility(value === 'all' ? null : value === 'active', dates)
}
const periodLabel = computed(() => {
  const { start_date, end_date } = filters.value
  const preset = periodValue(start_date, end_date)
  return preset === 'custom' ? rangeLabel(start_date, end_date) || 'Custom range' : 'Last ' + preset + ' days'
})
function applyDates(dates: Partial<AgentStatsFilters>, visibility: string) {
  if (props.projectId == null) setUsageVisibility(visibility, dates)
  else void agents.setFilters(dates)
}
function jumpUsage() {
  usage.value?.querySelector('h2')?.focus({ preventScroll: true })
  usage.value?.scrollIntoView?.({ block: 'start', behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
}

// Tool allowances and service health belong to the local installation. The
// task, queue, reporting and connected-account scopes stay independent.
const { hostStatuses, hostStatusSummary, loadHostStatuses, applyHostStatuses } =
  useHomeAgentHostStatuses(isShell, false)
const quotas = useHomeSubscriptions()
async function refreshHostPanel() {
  await Promise.all([loadHostStatuses(), quotas.load(true)])
}
const { health, checking, systemBusy, statusTone, statusLabel, systemFacts, loadHealth, runSystemAction } =
  useHomeSystemStatus({ onDoctorResult: applyHostStatuses, onRepairComplete: refreshHostPanel })
let disposed = false
onBeforeUnmount(() => { disposed = true })
onMounted(() => {
  void agents.load()
  void loadHealth()
  void loadHostStatuses()
  // Dispatch native quota probes after the bulk work and report requests.
  queueMicrotask(() => { if (!disposed) void quotas.load() })
})

const refreshing = ref(false)
async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await Promise.all([props.refreshScope(), activeTasks.value?.refresh(), capacityControl.value?.refresh(),
      agents.load(), loadHealth(), refreshHostPanel()])
  } finally { refreshing.value = false }
}
function confirmRepair() {
  repairOpen.value = false
  void runSystemAction('repair')
}
</script>

<template>
  <component
    :is="projectId ? ProjectPageHeader : UiPageHeader"
    :project-id="projectId"
    :title="projectId ? projectName || 'Project' : 'Workspace overview'"
    class="home-project-header"
  >
    <template #actions>
      <div class="home-header-actions">
        <RouterLink
          v-if="!projectId"
          to="/?view=projects"
          aria-current-value="false"
          class="focus-ring projects-jump"
          aria-label="Projects"
          title="Projects"
        >
          <UiIcon name="folder" />
        </RouterLink>
        <UiIconButton
          aria-label="Refresh"
          title="Refresh"
          :loading="refreshing"
          :disabled="!!systemBusy"
          @click="refresh"
        >
          <UiIcon name="refresh" />
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiButton
          variant="ghost"
          class="section-jump"
          icon-left="queue-list"
          @click="activeTasks?.jump()"
        >
          <span><span class="jump-label">Active </span>tasks</span>
        </UiButton>
        <UiButton
          class="usage-jump"
          variant="ghost"
          icon-left="chart-bar"
          @click="jumpUsage"
        >
          Usage
        </UiButton>
        <UiButton
          class="date-button"
          icon-left="calendar"
          icon-right="chevron-down"
          aria-haspopup="dialog"
          @click="period?.open()"
        >
          <span
            v-if="!projectId"
            class="range-scope"
          >{{ scopes.find(scope => scope.key === usageVisibility)?.label }} projects</span>
          {{ periodLabel }}
        </UiButton>
        <slot name="actions" />
      </div>
    </template>
  </component>
  <ActiveTaskList
    ref="activeTasks"
    :project-id="projectId"
  >
    <template #queues>
      <DeliveryCapacityControl
        ref="capacityControl"
        :project-id="projectId"
      />
    </template>
    <template #summary>
      <slot name="reminder">
        <button
          type="button"
          class="review-summary focus-ring"
          @click="jumpUsage"
        >
          <span class="review-title">
            First-review acceptance
            <UiIcon name="chevron-right" />
          </span>
          <UiSkeleton
            v-if="loading && !review"
            width="85%"
          />
          <template v-else-if="review?.reviewed && review.rate != null">
            <span class="review-track">
              <span :style="{ width: review.rate * 100 + '%' }" />
            </span>
            <span class="review-tally">
              <strong>{{ formatDeliveryValue(review.rate, 'first_review_acceptance') }}</strong>
              {{ review.accepted.toLocaleString() }} of {{ review.reviewed.toLocaleString() }} tickets
            </span>
          </template>
          <span v-else>{{ !review || review.coverage.status === 'unavailable' ? 'History unavailable' : 'No reviews' }}</span>
          <span>
            {{ scopes.find(scope => scope.key === usageVisibility)?.label }} projects · {{ periodLabel }}
            <template v-if="summary && error"> · Previous results</template>
            <template v-else-if="summary && loading"> · Refreshing…</template>
          </span>
        </button>
      </slot>
    </template>
    <template #tools>
      <HomeAgentHostStatus
        :state="hostStatuses"
        :summary="hostStatusSummary"
        :subscriptions="quotas.subscriptions"
        :project="!!projectId"
        @refresh="refreshHostPanel"
      />
    </template>
    <template #activity>
      <DeliveryActivity
        :summary="summary"
        :loading="loading"
        :error="error"
        :period="periodLabel"
        @choose="period?.open()"
        @retry="agents.load()"
      />
    </template>
    <template #brief>
      <HomeSystemStatusCard
        :health="health"
        :checking="checking"
        :is-shell="isShell"
        :status-tone="statusTone"
        :status-label="statusLabel"
        :system-facts="systemFacts"
        :system-busy="systemBusy"
        @restart="runSystemAction('restart')"
        @doctor="runSystemAction('doctor')"
        @repair="repairOpen = true"
        @refresh="loadHealth"
      />
    </template>
  </ActiveTaskList>
  <div
    ref="usage"
    class="usage-anchor"
  >
    <AgentActivitySection
      :summary="summary"
      :loading="loading"
      :error="error"
      :filters="filters"
      :global="!projectId"
      @filters="agents.setFilters"
      @retry="agents.load()"
    >
      <template
        v-if="!projectId"
        #scope
      >
        <div class="usage-scope">
          <span>Projects</span>
          <UiSegmentedControl
            :model-value="usageVisibility"
            :options="scopes"
            label="Project visibility"
            @update:model-value="setUsageVisibility"
          />
        </div>
      </template>
    </AgentActivitySection>
  </div>
  <ReportingPeriod
    ref="period"
    :filters="filters"
    :visibility="projectId ? undefined : usageVisibility"
    :scopes="scopes"
    @apply="applyDates"
  />
  <UiConfirmDialog
    v-model="repairOpen"
    title="Install or repair StackOS?"
    description="This reinstalls local StackOS assets and restarts the service. The service will be briefly unavailable."
    confirm-label="Install or repair"
    cancel-label="Cancel"
    tone="primary"
    @confirm="confirmRepair"
    @cancel="repairOpen = false"
  />
</template>

<style scoped>
.home-header-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; min-width: 0; }
.home-project-header :deep(.ui-page-header__layout) { align-items: center; }
.home-project-header :deep(.ui-page-header__layout > div:first-child) { flex-basis: max-content; }
@media (min-width: 941px) {
  .home-project-header { min-height: var(--project-chooser-height); margin-block-end: var(--rail-gap); padding-bottom: 0; }
}
.projects-jump { height: 36px; width: 36px; display: grid; place-content: center; border-radius: 50%; }
.projects-jump:hover { background: var(--hover); }
.review-summary { display: grid; gap: 6px; text-align: left; width: 100%; padding: 14px 16px; font-size: 12px; color: var(--muted); background: var(--soft); border-radius: var(--radius-md); font-variant-numeric: tabular-nums; }
.review-summary:hover { background: var(--hover); }
.review-title, .review-tally { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.review-title, .review-tally strong { color: var(--text); font-size: 14px; font-weight: 550; }
.review-track { margin-top: 4px; height: 9px; border-radius: 12px; background: var(--line-strong); }
.review-track > span { display: block; height: 100%; border-radius: inherit; background: var(--orange); }
/* The full Usage trend, with its drill-down, remains below the task list. */
@container dashboard (width < 1100px) {
  .review-summary { display: none; }
}
.home-header-actions :deep(.ui-button__label) { display: inline-flex; flex-wrap: wrap; gap: 7px; align-items: center; }
.date-button { max-width: 100%; }
.range-scope { border-right: 1px solid var(--line-strong); padding-right: 10px; margin-right: 2px; }
.usage-anchor { scroll-margin-top: 18px; }
@media (max-width: 1220px) {
  .home-header-actions :is(.section-jump, .usage-jump, .date-button) { padding-inline: 9px; font-size: 13px; }
}
@media (max-width: 1090px) {
  .range-scope { display: none; }
}
@container dashboard (660px <= width < 815px) {
  .home-header-actions { gap: 2px; }
  .home-header-actions :is(.section-jump, .usage-jump, .date-button) { padding-inline: 8px; }
  .home-header-actions :deep(.section-jump .ui-icon), .home-header-actions :deep(.usage-jump .ui-icon), .jump-label { display: none; }
  .section-jump { text-transform: capitalize; }
}
@media (max-width: 640px) {
  .home-header-actions { gap: 3px; }
  .home-header-actions :is(.section-jump, .usage-jump, .date-button) { font-size: 12px; padding-inline: 7px; }
  .home-header-actions :deep(.section-jump .ui-icon), .home-header-actions :deep(.usage-jump .ui-icon), .jump-label { display: none; }
  .section-jump { text-transform: capitalize; }
}
</style>
