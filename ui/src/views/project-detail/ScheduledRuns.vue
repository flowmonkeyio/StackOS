<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import { storeToRefs } from 'pinia'
import StatusBadge from '@/components/StatusBadge.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import WorkTime from '@/components/domain/WorkTime.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import RunAbortDialog from '@/components/domain/RunAbortDialog.vue'
import { UiButton, UiDescriptionList, UiIcon, UiIconButton, UiSidePanel } from '@/components/ui'
import { canFocusControl } from '@/components/ui/overlayStack'
import { resolveStatus } from '@/design/status'
import { copyTextToClipboard } from '@/lib/clipboard'
import { formatAbsoluteDateTime, formatRelativeDateTime, formatDurationMinutes, formatDurationBetween } from '@/lib/stackos/time'
import { useSchedulesStore, type ScheduledRun, type ScheduledJob } from '@/stores/schedules'
import ScheduleList from './ScheduleList.vue'
import ScheduledNativeUsage from './ScheduledNativeUsage.vue'

const props = defineProps<{ projectId: number; schedule?: ScheduledJob }>()
const emit = defineEmits<{ clear: []; retry: []; dismiss: []; remember: [row: ScheduledRun, source: 'link' | 'name' | 'detail'] }>()
const store = useSchedulesStore()
const { runs, runsLoading, runsError, runsAt, nextCursor } = storeToRefs(store)
const search = defineModel<string>('search', { default: '' })
const status = defineModel<string>('status', { default: '' })
const domain = (row: ScheduledRun) => row.native_execution || !row.run_plan_id ? 'agentRequest' : 'run'
const statusLabel = (row: ScheduledRun) => resolveStatus(domain(row), row.status).label
const options = computed(() => {
  const labels = new Set(runs.value.map(statusLabel))
  if (status.value) labels.add(status.value)
  return [{ value: '', label: 'All statuses' }, ...Array.from(labels, label => ({ value: label, label }))]
})
const result = (row: ScheduledRun) => row.error || row.summary || row.outcome_status || 'Not reported'
const workflow = (row: ScheduledRun) => row.workflow_title ?? row.template_key ?? 'Prompt'
const rows = computed(() => {
  const term = search.value.trim().toLowerCase()
  return runs.value.filter(row => (!props.schedule || row.schedule_id === props.schedule.id) && (!status.value || statusLabel(row) === status.value) &&
    [row.schedule_name, workflow(row), row.summary, row.error, statusLabel(row), '#' + row.request_id, row.task_key]
      .some(value => value?.toLowerCase().includes(term)))
})
const selected = ref('')
const copyStatus = ref('')
function identity(row: ScheduledRun) {
  return JSON.stringify([props.projectId, row.request_id, row.schedule_id, row.run_plan_id, row.task_key, row.native_execution?.invocation_id])
}
const active = computed(() => selected.value ? rows.value.find(row => identity(row) === selected.value) : undefined)
function dismiss() {
  selected.value = ''
  emit('dismiss')
}
onBeforeUpdate(() => { if (selected.value && !active.value) dismiss() })
function inspect(row: ScheduledRun, source: 'name' | 'detail') {
  emit('remember', row, source)
  selected.value = identity(row)
  copyStatus.value = ''
}
function follow(row: ScheduledRun, event: MouseEvent) {
  if (!event.defaultPrevented && !event.button && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) emit('remember', row, 'link')
}
async function copy(row: ScheduledRun) {
  const text = result(row)
  const ok = await copyTextToClipboard(text)
  if (active.value && identity(row) === selected.value && result(active.value) === text) {
    copyStatus.value = ok ? 'Result copied.' : 'Copy failed. Select the result and copy it manually.'
  }
}
const link = (row: ScheduledRun) => ({ path: '/projects/' + props.projectId + '/tasks', query: { view: 'graph', task: row.task_key } })
function target(row: ScheduledRun) {
  if (runsError.value || row.native_execution || !row.run_plan_id || row.project_id !== props.projectId) return null
  return { projectId: props.projectId, runPlanId: row.run_plan_id, taskKey: row.task_key ?? undefined, title: row.schedule_name, status: row.status, automated: true }
}
function duration(row: ScheduledRun): string {
  if (row.duration_seconds != null) return row.duration_seconds === 0 ? '0s' : formatDurationMinutes(row.duration_seconds / 60)
  if (row.ended_at || row.active_execution) return formatDurationBetween(row.started_at, row.ended_at)
  return '—'
}
function refresh() { return store.refreshRuns(props.projectId) }
function refreshAfterAbort() { return store.refreshRunsAfterAbort(props.projectId) }
const historyPanel = ref<HTMLElement>()
const closeRun = ref<InstanceType<typeof UiButton>>()
function abortReturn(row: ScheduledRun, inspector = false) {
  const original = identity(row)
  return () => {
    const panel = historyPanel.value
    if (!panel) return
    const current = rows.value.find(item => identity(item) === original)
    const control = inspector && selected.value === original
      ? closeRun.value?.$el
      : current && panel.querySelector(`[data-run-request="${current.request_id}"] [data-run-trigger="detail"]`)
    const fallback = control ?? panel.querySelector('input[type="search"]')
    if (fallback instanceof HTMLElement && canFocusControl(fallback)) fallback.focus({ preventScroll: true })
  }
}
</script>

<template>
  <div
    ref="historyPanel"
    role="tabpanel"
    aria-labelledby="cs-tab-runs"
    class="min-w-0"
  >
    <RunAbortDialog :refreshing="runsLoading" />
    <ScheduleList
      v-model:search="search"
      v-model:status="status"
      history
      :count="rows.length"
      :total="runs.length"
      :options="options"
      :accepted-at="runsAt"
      :loading="runsLoading"
      :error="runsError"
      @retry="emit('retry')"
      @clear="emit('clear')"
    >
      <template #scope>
        <div
          v-if="schedule"
          class="flex items-center gap-2 px-[var(--inset)] pt-2"
        >
          <span class="min-w-0">{{ schedule.name ?? schedule.kind }}</span>
          <UiIconButton
            size="sm"
            aria-label="Clear schedule filter"
            @click="emit('clear')"
          >
            <UiIcon name="close" />
          </UiIconButton>
        </div>
      </template>
      <table aria-label="Automation runs">
        <thead>
          <tr>
            <th
              scope="col"
              class="w-[20%]"
            >
              Run
            </th>
            <th
              scope="col"
              class="w-[11%]"
            >
              Started
            </th>
            <th
              scope="col"
              class="w-[12%]"
            >
              Status
            </th>
            <th
              scope="col"
              class="w-[10%]"
            >
              Work time
            </th>
            <th scope="col">
              Result
            </th>
            <th
              scope="col"
              class="w-[24%]"
            >
              Usage
            </th>
            <th
              scope="col"
              class="w-[126px]"
            >
              <span class="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="identity(row)"
            :data-run-request="row.request_id"
          >
            <td class="identity">
              <button
                class="schedule-name focus-ring"
                data-run-trigger="name"
                @click="inspect(row, 'name')"
              >
                <span class="min-w-0">
                  <strong>{{ row.schedule_name }}</strong>
                  <small>{{ workflow(row) }}</small>
                  <small :title="row.native_execution?.thread_id ?? undefined">Request #{{ row.request_id }}{{ row.native_execution?.thread_id ? ' · Session recorded' : '' }}</small>
                </span>
              </button>
            </td>
            <td data-title="Started">
              <span :title="formatAbsoluteDateTime(row.started_at)">{{ formatRelativeDateTime(row.started_at) }}</span>
            </td>
            <td data-title="Status">
              <StatusBadge
                :domain="domain(row)"
                :status="row.status"
              />
            </td>
            <td data-title="Work time">
              <span v-if="row.native_execution">{{ duration(row) }}</span>
              <WorkTime
                v-else
                :item="row"
                :execution="row.active_execution && 'ticket_key' in row.active_execution ? row.active_execution : null"
                class="scheduled-run-work-time"
              />
            </td>
            <td data-title="Result">
              <div
                class="line-clamp-3"
                :title="result(row)"
                :class="row.error && 'text-danger-fg'"
              >
                {{ result(row) }}
              </div>
            </td>
            <td
              data-title="Usage"
              class="usage-cell"
            >
              <ScheduledNativeUsage
                v-if="row.native_execution || !row.agent_stats"
                :row="row"
              />
              <AgentUsageSummary
                v-else
                :metrics="row.agent_stats"
                compact
                inline
              />
            </td>
            <td class="run-actions">
              <div class="flex items-center justify-end">
                <RunAbortAction
                  v-if="target(row)"
                  :target="target(row)"
                  :refresh-after-abort="refreshAfterAbort"
                  :restore-focus="abortReturn(row)"
                />
                <UiIconButton
                  :aria-label="'View run ' + row.request_id"
                  data-run-trigger="detail"
                  @click="inspect(row, 'detail')"
                >
                  <UiIcon name="chevron-right" />
                </UiIconButton>
              </div>
              <RouterLink
                v-if="row.task_key"
                :to="link(row)"
                data-run-trigger="link"
                class="work-link focus-ring"
                :aria-label="'View in Work · ' + row.schedule_name + ' · Request ' + row.request_id"
                @click.capture="follow(row, $event)"
              >
                View in Work
              </RouterLink>
            </td>
          </tr>
        </tbody>
      </table>
      <template #footer>
        <div
          v-if="runs.length || nextCursor != null"
          class="run-footer"
        >
          <span>Native input includes cached tokens. Task usage is separate.</span>
          <UiButton
            v-if="nextCursor != null"
            size="sm"
            icon-right="chevron-down"
            :loading="runsLoading"
            @click="store.refreshRuns(projectId, true)"
          >
            Load more runs
          </UiButton>
          <span v-else>End of history</span>
        </div>
      </template>
    </ScheduleList>
    <UiSidePanel
      :model-value="!!active"
      :title="active?.schedule_name"
      :description="'Request #' + active?.request_id"
      @close="dismiss"
    >
      <div
        v-if="active"
        class="space-y-5 [overflow-wrap:anywhere]"
      >
        <div class="flex flex-wrap items-center gap-3">
          <StatusBadge
            :domain="domain(active)"
            :status="active.status"
          />
          {{ formatAbsoluteDateTime(active.started_at) }}
        </div>
        <p
          v-if="runsLoading || runsError"
          role="status"
          class="text-fg-muted"
        >
          {{ runsLoading ? 'Refreshing runs…' : 'Showing last accepted data. ' + runsError }}
          <UiButton
            v-if="!runsLoading"
            size="sm"
            @click="refresh"
          >
            Retry
          </UiButton>
        </p>
        <section class="space-y-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="t-h3">
              Result
            </h3>
            <UiButton
              v-if="active.error || active.summary || active.outcome_status"
              size="sm"
              icon-left="copy"
              @click="copy(active)"
            >
              Copy result
            </UiButton>
          </div>
          <p
            v-if="copyStatus"
            role="status"
          >
            {{ copyStatus }}
          </p>
          <p
            class="whitespace-pre-wrap"
            :class="active.error && 'text-danger-fg'"
          >
            {{ result(active) }}
          </p>
        </section>
        <UiDescriptionList
          :items="[
            { label: 'Source', value: workflow(active) },
            { label: 'Work time', slot: 'duration' },
            { label: 'Ended', value: formatAbsoluteDateTime(active.ended_at) },
            { label: 'Native session', value: active.native_execution?.thread_id ?? 'Not reported' },
            ...(active.run_plan_id ? [{ label: 'Run plan', value: '#' + active.run_plan_id }] : []),
            ...(active.task_key ? [{ label: 'Task', value: active.task_key }] : []),
          ]"
        >
          <template #duration>
            <span v-if="active.native_execution">{{ duration(active) }}</span>
            <WorkTime
              v-else
              :item="active"
              :execution="active.active_execution && 'ticket_key' in active.active_execution ? active.active_execution : null"
            />
          </template>
        </UiDescriptionList>
        <section class="space-y-2">
          <h3 class="t-h3">
            Main thread usage
          </h3>
          <ScheduledNativeUsage :row="active" />
          <p class="text-xs text-fg-muted">
            Native input includes cached tokens.
          </p>
        </section>
        <section
          v-if="active.task_key && active.agent_stats"
          class="space-y-2"
        >
          <h3 class="t-h3">
            Task usage
          </h3>
          <AgentUsageSummary
            :metrics="active.agent_stats"
            compact
            inline
          />
          <p class="text-xs text-fg-muted">
            Totals cover the whole linked task.
          </p>
        </section>
      </div>
      <template #footer>
        <template v-if="active">
          <RunAbortAction
            v-if="target(active)"
            :target="target(active)"
            :refresh-after-abort="refreshAfterAbort"
            :restore-focus="abortReturn(active, true)"
          />
          <UiButton
            ref="closeRun"
            variant="ghost"
            @click="dismiss"
          >
            Close
          </UiButton>
          <RouterLink
            v-if="active.task_key"
            :to="link(active)"
            class="work-link focus-ring"
          >
            View in Work <UiIcon name="arrow-right" />
          </RouterLink>
        </template>
      </template>
    </UiSidePanel>
  </div>
</template>

<style scoped>
.run-actions { text-align: right; }
.work-link { display: inline-flex; min-height: 32px; align-items: center; gap: 4px; border-radius: 6px; color: var(--color-fg-link); font-size: 13px; font-weight: 540; }
.work-link:hover { text-decoration: underline; }
.run-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; padding: var(--inset); border-top: 1px solid var(--line); color: var(--muted); font-size: 13px; }
@container (max-width: 835px) {
  .run-actions { grid-column: 1 / -1; text-align: left; }
  .run-actions > div { position: absolute; top: 14px; right: var(--inset); }
  .identity .schedule-name { max-width: calc(100% - 82px); }
}
</style>
