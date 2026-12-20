<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, provide, ref } from 'vue'
import { storeToRefs } from 'pinia'
import TabBar from '@/components/TabBar.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiCallout, UiConfirmDialog, UiDropdownMenu, UiIcon, UiIconButton, UiSwitch } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import { formatApiError } from '@/lib/client'
import { subscribeUsageUpdates, type UsageFeedState } from '@/lib/usageUpdates'
import { usageFeedKey } from '@/composables/useUsageFeed'
import { useSchedulesStore, type ScheduledJob } from '@/stores/schedules'
import ScheduleEditor from './ScheduleEditor.vue'
import ScheduleList from './ScheduleList.vue'
import ScheduledRuns from './ScheduledRuns.vue'
import { useRunHistoryLocation } from './useRunHistoryLocation'
import { readableSchedule } from './schedulePresentation'

const store = useSchedulesStore()
const { projectId } = useProjectRouteScope()
const { items, loading, error, saving, schedulesAt, runsLoading } = storeToRefs(store)
const { activeTab, runSearch, runStatus, schedule, remember, clearReturn, clearRuns, readRuns, restore } = useRunHistoryLocation(projectId)
const scopedJob = computed(() => items.value.find(row => row.id === schedule.value))
const tabs = [{ key: 'automations', label: 'Automations' }, { key: 'runs', label: 'Runs' }]
const history = computed(() => activeTab.value === 'runs')
const search = ref('')
const status = ref('')
const filters = [
  { value: '', label: 'All statuses' }, { value: 'enabled', label: 'Enabled' },
  { value: 'disabled', label: 'Disabled' }, { value: 'setup', label: 'Needs setup' },
]
const editing = ref(false)
const editorVersion = ref(0)
const selectedJob = ref<ScheduledJob | null>(null)
const removing = ref<ScheduledJob | null>(null)
const actionError = ref<string | null>(null)
const canChange = computed(() => schedulesAt.value != null && !error.value && !saving.value && store.currentProjectId === projectId.value)
const shown = computed(() => {
  const term = search.value.trim().toLowerCase()
  return items.value.filter(job => {
    if (status.value === 'enabled' && !job.enabled || status.value === 'disabled' && job.enabled || status.value === 'setup' && !job.setup_issue) return false
    return [job.name, job.kind, job.template_key || 'Prompt', job.goal, job.timezone, job.cron_expr, readableSchedule(job.cron_expr)]
      .some(value => value?.toLowerCase().includes(term))
  }).sort((a, b) => (a.next_run_at ? Date.parse(a.next_run_at) : Infinity) - (b.next_run_at ? Date.parse(b.next_run_at) : Infinity))
})
const { refresh } = useProjectScopedLoader({
  projectId,
  load: ({ projectId }) => Promise.all([store.refresh(projectId), readRuns(projectId)]).then(restore),
  onScopeExit: () => store.reset(),
})
const feed = ref<UsageFeedState>({ status: 'connecting', receivedAt: null })
provide(usageFeedKey, feed)
const unsubscribe = subscribeUsageUpdates(projectId.value, {
  connection: state => { feed.value = state },
  usage: updates => { if (updates) store.applyUsage(updates); else void refresh() },
  status: () => { void refresh() }, resume: () => { void refresh() },
})
onBeforeUnmount(unsubscribe)

function owns(job: ScheduledJob) {
  return items.value.some(current => current.project_id === projectId.value && current.id === job.id && current.kind === job.kind)
}
onBeforeUpdate(() => {
  if (schedulesAt.value == null || (selectedJob.value && !owns(selectedJob.value))) {
    editing.value = false
    selectedJob.value = null
  }
  if (removing.value && !owns(removing.value)) removing.value = null
  if (schedulesAt.value == null) actionError.value = null
})

function clear() { search.value = ''; status.value = '' }
function edit(job: ScheduledJob | null) {
  if (!canChange.value || (job && !owns(job))) return
  selectedJob.value = job
  ++editorVersion.value
  editing.value = true
  actionError.value = null
}
function viewRuns(job: ScheduledJob) {
  clearRuns()
  schedule.value = job.id
  activeTab.value = 'runs'
  void nextTick(() => document.getElementById('cs-tab-runs')?.focus())
}
async function toggle(job: ScheduledJob, enabled: boolean) {
  if (!canChange.value || !owns(job)) return
  if (enabled && job.setup_issue) { edit(job); return }
  actionError.value = null
  try { await store.toggle(projectId.value, job.id, enabled) }
  catch (cause) { actionError.value = formatApiError(cause) }
}
async function remove() {
  if (!removing.value || !canChange.value || !owns(removing.value)) return
  actionError.value = null
  try { await store.remove(projectId.value, removing.value.id); removing.value = null }
  catch (cause) { actionError.value = formatApiError(cause) }
}
</script>

<template>
  <ProjectPageHeader
    :project-id="projectId"
    title="Automations"
    description="Runs only while StackOS is open. Missed runs are skipped."
    show-project-status
  >
    <template #actions>
      <UiIconButton
        :aria-label="history ? 'Refresh runs' : 'Refresh automations'"
        :title="history ? 'Refresh runs' : 'Refresh automations'"
        :disabled="history ? runsLoading : loading || saving"
        @click="history ? readRuns(projectId).then(restore) : store.refresh(projectId)"
      >
        <UiIcon name="refresh" />
      </UiIconButton>
      <UiButton
        v-if="!history"
        variant="primary"
        icon-left="plus"
        :disabled="!canChange"
        @click="edit(null)"
      >
        New automation
      </UiButton>
    </template>
  </ProjectPageHeader>
  <TabBar
    :tabs="tabs"
    :active-key="activeTab"
    aria-label="Automations"
    @change="activeTab = $event"
  />
  <div
    v-if="!history"
    role="tabpanel"
    aria-labelledby="cs-tab-automations"
    class="min-w-0 space-y-3"
  >
    <UiCallout
      v-if="actionError && !removing"
      tone="danger"
      title="Automation change failed"
    >
      {{ actionError }}
    </UiCallout>
    <ScheduleList
      v-model:search="search"
      v-model:status="status"
      :options="filters"
      :count="shown.length"
      :total="items.length"
      :accepted-at="schedulesAt"
      :loading="loading"
      :error="error"
      @retry="store.refresh(projectId)"
      @clear="clear"
    >
      <table aria-label="Automations">
        <thead>
          <tr>
            <th
              scope="col"
              class="w-[26%]"
            >
              Automation
            </th>
            <th
              scope="col"
              class="w-[23%]"
            >
              Schedule
            </th>
            <th scope="col">
              Next run
            </th>
            <th
              scope="col"
              class="w-[18%]"
            >
              Last run
            </th>
            <th
              scope="col"
              class="w-[80px]"
            >
              Enabled
            </th>
            <th
              scope="col"
              class="w-[72px]"
            >
              <span class="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in shown"
            :key="row.id"
          >
            <td class="identity">
              <button
                class="schedule-name focus-ring"
                :disabled="!canChange"
                @click="edit(row)"
              >
                <span class="kind"><UiIcon :name="row.template_key ? 'git-branch' : 'chat'" /></span>
                <span class="min-w-0"><strong>{{ row.name ?? row.kind }}</strong><small>{{ row.template_key ?? 'Prompt' }}</small></span>
              </button>
            </td>
            <td data-title="Schedule">
              <span :title="row.cron_expr">{{ readableSchedule(row.cron_expr) }}</span>
              <small>{{ row.timezone ?? 'Timezone not set' }}</small>
            </td>
            <td data-title="Next run">
              {{ !row.enabled ? 'Disabled' : row.next_run_at ? formatAbsoluteDateTime(row.next_run_at) : 'Not reported' }}
            </td>
            <td data-title="Last run">
              <button
                v-if="row.setup_issue || row.last_run_status"
                class="focus-ring min-h-7 cursor-pointer rounded-full"
                :title="row.setup_issue ?? 'View runs'"
                :disabled="!!row.setup_issue && !canChange"
                @click="row.setup_issue ? edit(row) : viewRuns(row)"
              >
                <StatusBadge
                  kind="job"
                  :status="row.setup_issue ? 'needs_setup' : row.last_run_status!"
                  :label="row.setup_issue ? 'Needs setup' : undefined"
                />
              </button>
              <span v-else>—</span>
              <span
                v-if="row.last_run_at"
                class="mt-1 block text-xs text-fg-muted"
                :title="formatAbsoluteDateTime(row.last_run_at)"
              >{{ formatRelativeDateTime(row.last_run_at) }}</span>
            </td>
            <td data-title="Enabled">
              <UiSwitch
                :model-value="row.enabled"
                :disabled="!canChange"
                :aria-label="'Enable ' + (row.name ?? row.kind)"
                @update:model-value="toggle(row, $event)"
              />
            </td>
            <td class="schedule-actions">
              <UiDropdownMenu
                placement="bottom-end"
                :aria-label="'Actions for ' + (row.name ?? row.kind)"
                :items="[
                  { key: 'edit', label: 'Edit automation', icon: 'edit', disabled: !canChange, onSelect: () => edit(row) },
                  { key: 'runs', label: 'View runs', icon: 'clock', onSelect: () => viewRuns(row) },
                  { key: 'remove', label: 'Remove automation', icon: 'trash', tone: 'danger', disabled: !canChange, onSelect: () => { removing = row; actionError = null } },
                ]"
              >
                <template #trigger="{ toggle: toggleMenu, open }">
                  <UiIconButton
                    :aria-label="'Actions for ' + (row.name ?? row.kind)"
                    data-dropdown-trigger
                    aria-haspopup="menu"
                    :aria-expanded="open"
                    @click="toggleMenu"
                  >
                    <UiIcon
                      name="more"
                      class="h-5 w-5"
                    />
                  </UiIconButton>
                </template>
              </UiDropdownMenu>
            </td>
          </tr>
        </tbody>
      </table>
    </ScheduleList>
  </div>
  <ScheduledRuns
    v-else
    v-model:search="runSearch"
    v-model:status="runStatus"
    :project-id="projectId"
    :schedule="scopedJob"
    @clear="clearRuns"
    @remember="remember"
    @retry="readRuns(projectId, store.loadMoreFailed).then(restore)"
    @dismiss="clearReturn"
  />
  <ScheduleEditor
    v-if="editing"
    :key="editorVersion"
    :project-id="projectId"
    :job="selectedJob"
    :source-error="error"
    @reload="edit"
    @close="editing = false"
    @saved="editing = false; clear()"
  />
  <UiConfirmDialog
    :model-value="!!removing"
    title="Remove automation?"
    :description="(removing?.name ?? removing?.kind ?? 'This automation') + ' will stop scheduling new requests. Existing runs stay in history.'"
    confirm-label="Remove automation"
    tone="danger"
    :loading="saving"
    @update:model-value="!$event && !saving && (removing = null)"
    @confirm="remove"
  >
    <UiCallout
      v-if="actionError || error"
      tone="danger"
      title="Could not remove automation"
    >
      {{ error || actionError }}
      <UiButton
        v-if="error"
        :loading="loading"
        @click="store.refresh(projectId)"
      >
        Retry
      </UiButton>
    </UiCallout>
  </UiConfirmDialog>
</template>

<style scoped>
.kind { display: grid; place-items: center; flex: none; width: 36px; height: 36px; border-radius: 50%; background: var(--soft); font-size: 19px; }
@container (835px < width <= 920px) or (max-width: 500px) {
  .kind { display: none; }
}
</style>
