<script setup lang="ts">
import { computed, inject, onBeforeUpdate, onMounted, onUpdated, ref } from 'vue'
import { routerKey } from 'vue-router'
import { UiButton, UiDialog, UiFormField, UiIcon, UiInput, UiLoadingState, UiSegmentedControl, UiSelect } from '@/components/ui'
import { useActiveTasks } from '@/composables/useActiveTasks'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import { taskPriorities } from '../task-tracker/taskPriority'
import { emptyFilters, matchesTask, taskAgent, taskScope, taskScopes, type TaskFilters } from './activeTaskFilters'
import ActiveTaskRow from './ActiveTaskRow.vue'

const props = withDefaults(defineProps<{ projectId?: number | null }>(), { projectId: null })
const { items, loading, error, asOf, feed, refresh } = useActiveTasks(props.projectId)
const router = inject(routerKey, null)
const section = ref<HTMLElement>()
const search = ref<HTMLElement>()
type Visit = { preview: boolean; path: string; href: string; top: number; query: string; filters: TaskFilters; projectId: number | null }
const history = router?.options.history
const previous = history?.state?.homeTasks as Visit | undefined
let origin = previous && previous.path === router?.currentRoute.value.fullPath && previous.projectId === props.projectId
  ? previous : undefined
const query = ref(origin?.query ?? '')
const filters = ref(origin?.filters ?? emptyFilters('active'))
const draft = ref(emptyFilters())
const editing = ref(false)
const counts = computed(() => {
  const counts: Record<string, number> = { active: 0, stopped: 0, waiting: 0, all: items.value.length }
  for (const item of items.value) {
    const scope = taskScope(item)
    counts[scope] = (counts[scope] ?? 0) + 1
  }
  return counts
})
const count = computed(() => asOf.value ? counts.value.active : undefined)
const scopes = computed(() => taskScopes.map(({ value, label }) => ({
  key: value, label: asOf.value ? label + ' ' + counts.value[value] : label, disabled: !asOf.value,
})))
const filtered = computed(() => items.value.filter(item => matchesTask(item, filters.value, query.value)))
const preview = computed(() => items.value.filter(item => matchesTask(item, draft.value, query.value)).length)
const applied = computed(() => [filters.value.priority, filters.value.agent, filters.value.project].filter(Boolean).length)
const projects = computed(() => [
  { label: 'All projects', value: '' },
  ...Array.from(new Map(items.value.map(row => [String(row.project_id), row.project.name])),
    ([value, label]) => ({ value, label })),
])
const agents = computed(() => [
  { label: 'All agents', value: '' },
  ...Array.from(new Set(items.value.map(taskAgent)), value => ({ value, label: value })),
])
const priorities = [{ key: '', label: 'Any' }, ...taskPriorities.map(key => ({ key, label: key.toUpperCase() }))]
const heading = computed(() => filters.value.status === 'stopped' ? 'Stopped tasks'
  : filters.value.status === 'waiting' ? 'Waiting tasks' : 'Active tasks')
const status = computed(() => error.value ? 'Refresh failed' : feed.value.status === 'reconnecting' ? 'Updates reconnecting'
  : feed.value.status === 'connecting' ? 'Connecting to updates…' : loading.value ? 'Refreshing…' : '')
let initial = !origin
function reconcile() {
  if (!asOf.value && error.value && (origin || !initial || query.value || editing.value)) {
    if (history?.state.homeTasks && history.location === router?.currentRoute.value.fullPath) {
      history.replace(history.location, { ...history.state, homeTasks: null })
    }
    initial = true
    editing.value = false
    draft.value = emptyFilters()
    filters.value = emptyFilters('active')
    origin = undefined
    query.value = ''
  }
  if (initial && asOf.value) {
    initial = false
    // If the only open work is stopped or queued, show it on entry.
    if (!count.value && items.value.length) filters.value = emptyFilters()
  }
}
reconcile()
onBeforeUpdate(reconcile)
function showFilters() {
  draft.value = { ...filters.value }
  editing.value = true
}
function apply() {
  filters.value = { ...draft.value }
  editing.value = false
}
function clear() {
  query.value = ''
  filters.value = emptyFilters(filters.value.status)
  search.value?.querySelector('input')?.focus({ preventScroll: true })
}
function jump() {
  section.value?.focus({ preventScroll: true })
  section.value?.scrollIntoView?.({ block: 'start', behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
}
// Retain controls only on the actual history entry. On return, locate the
// same graph link after the accepted bulk read, even across project changes.
function remember(event: MouseEvent) {
  if (event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  const source = event.target instanceof Element && event.target.closest('a.active-task-row__link, .task-preview')
  if (!source) return
  const link = source.closest('.active-task-row')?.querySelector('a.active-task-row__link')
  const path = router?.currentRoute.value.fullPath
  if (!link || !path || history?.location !== path) return
  const href = link.getAttribute('href')
  if (!href) return
  const homeTasks: Visit = {
    preview: source !== link, path, href, top: link.getBoundingClientRect().top, query: query.value,
    filters: { ...filters.value }, projectId: props.projectId,
  }
  history.replace(path, { ...history.state, homeTasks })
}
function restore() {
  if (!origin || !section.value || !asOf.value || loading.value || router?.currentRoute.value.fullPath !== origin.path) return
  const visit = origin
  origin = undefined
  if (document.activeElement !== document.body) return
  const link = [...section.value.querySelectorAll<HTMLElement>('a.active-task-row__link')]
    .find(item => item.getAttribute('href') === visit.href)
  const preview = visit.preview && link?.closest('.active-task-row')?.querySelector<HTMLElement>('.task-preview')
  const target = preview || link || search.value?.querySelector('input')
  target?.focus({ preventScroll: true })
  if (link) {
    const delta = link.getBoundingClientRect().top - visit.top
    if (delta) window.scrollBy({ top: delta, behavior: 'instant' })
  } else section.value.scrollIntoView?.({ block: 'start' })
}
onMounted(restore)
onUpdated(restore)
defineExpose({ refresh, count, jump })
</script>

<template>
  <div
    class="dash-sections"
    :class="{ short: items.length < 7 }"
  >
    <section
      ref="section"
      class="active-task-list focus-ring"
      aria-label="Active tasks"
      :aria-busy="loading"
      tabindex="-1"
      @click.capture="remember"
    >
      <div class="task-controls">
        <h2>{{ heading }}</h2>
        <div
          ref="search"
          class="task-search"
        >
          <UiInput
            :model-value="query"
            type="search"
            aria-label="Search tasks"
            placeholder="Search tasks"
            clearable
            @update:model-value="query = String($event ?? '')"
          >
            <template #prefix>
              <UiIcon name="search" />
            </template>
          </UiInput>
          <UiButton
            icon-left="filter"
            :disabled="!asOf"
            @click="showFilters"
          >
            Filter{{ applied ? ' ' + applied : '' }}
          </UiButton>
        </div>
        <UiSegmentedControl
          :model-value="filters.status"
          :options="scopes"
          label="Task status"
          @update:model-value="filters.status = String($event)"
        />
        <div class="task-queues">
          <slot name="queues" />
        </div>
      </div>
      <div
        v-if="error"
        role="alert"
        class="task-error"
      >
        <span>{{ error }}<template v-if="asOf"> Previously loaded tasks are shown.</template></span>
        <UiButton
          size="sm"
          :loading="loading"
          @click="refresh()"
        >
          Retry
        </UiButton>
      </div>
      <UiLoadingState
        v-if="loading && !asOf"
        shape="rows"
        aria-label="Loading active tasks"
        label="Loading active tasks…"
      />
      <div
        v-else-if="filtered.length"
        class="task-table"
      >
        <div
          class="task-labels"
          aria-hidden="true"
        >
          <span>Task</span><span>Agent</span><span>Tickets</span><span>Status</span><span>Work time</span>
        </div>
        <ul>
          <ActiveTaskRow
            v-for="task in filtered"
            :key="`${task.project_id}:${task.key}`"
            :task="task"
            :global="projectId === null"
          />
        </ul>
      </div>
      <p
        v-else-if="asOf && !items.length"
        class="empty"
      >
        No tasks are in progress{{ projectId === null ? '' : ' in this project' }}.
      </p>
      <p
        v-else-if="asOf"
        class="empty"
      >
        No matching tasks.
        <UiButton
          v-if="filters.status !== 'all'"
          size="sm"
          @click="filters = emptyFilters(); query = ''"
        >
          Show all tasks
        </UiButton>
      </p>
      <div
        v-if="asOf"
        class="task-foot"
      >
        <span role="status">
          <template v-if="query || applied">{{ filtered.length }} {{ filtered.length === 1 ? 'match' : 'matches' }}</template>
          <template v-else>{{ filtered.length }} {{ filtered.length === 1 ? 'task' : 'tasks' }}</template>
          · <time :datetime="asOf">{{ formatAbsoluteDateTime(asOf) }}</time>
          <template v-if="status"> · {{ status }}</template>
        </span>
        <UiButton
          v-if="query || applied"
          variant="link"
          @click="clear"
        >
          Clear filters
        </UiButton>
      </div>
      <UiDialog
        v-model="editing"
        title="Filter tasks"
        size="sm"
      >
        <div class="grid gap-4">
          <UiFormField label="Status">
            <UiSelect
              v-model="draft.status"
              :options="taskScopes"
            />
          </UiFormField>
          <UiFormField
            v-if="projectId === null"
            label="Project"
          >
            <UiSelect
              v-model="draft.project"
              :options="projects"
            />
          </UiFormField>
          <UiFormField label="Agent">
            <UiSelect
              v-model="draft.agent"
              :options="agents"
            />
          </UiFormField>
          <div class="grid gap-2">
            <span>Priority</span>
            <UiSegmentedControl
              :model-value="draft.priority"
              :options="priorities"
              label="Priority"
              @update:model-value="draft.priority = String($event)"
            />
          </div>
        </div>
        <template #footer>
          <UiButton
            variant="ghost"
            @click="draft = emptyFilters()"
          >
            Reset
          </UiButton>
          <UiButton
            variant="primary"
            @click="apply"
          >
            Show {{ preview }} {{ preview === 1 ? 'task' : 'tasks' }}
          </UiButton>
        </template>
      </UiDialog>
    </section>
    <div
      v-if="$slots.brief"
      class="brief"
    >
      <slot name="brief" />
    </div>
  </div>
</template>

<style scoped>
.dash-sections { container: dashboard / inline-size; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: start; gap: var(--space); }
.active-task-list, .brief { grid-column: 1 / -1; min-width: 0; }
.active-task-list { padding: var(--inset); border-radius: var(--radius); background: var(--panel); container: active-tasks / inline-size; scroll-margin-top: 18px; }
.brief { display: grid; align-content: start; gap: var(--space); }
.task-controls { display: grid; grid-template-columns: 1fr auto; gap: 14px 8px; align-items: center; margin-bottom: 14px; }
h2 { font-size: 20px; font-weight: 550; line-height: 1.25; letter-spacing: -.025em; }
.task-search, .task-error, .task-foot, .empty { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.task-search { justify-self: end; width: min(310px, 100%); }
.task-search > .ui-button { border: 1px solid var(--line); background: var(--panel); border-radius: 11px; min-height: 38px; }
.task-controls > .ui-segmented-control { justify-self: start; }
.task-controls :deep([role=tab]) { font-size: 12.5px; }
.task-queues { justify-self: end; }
.task-error, .empty, .task-foot { color: var(--muted); font-size: 12px; flex-wrap: wrap; }
.task-error { color: var(--amber); padding-bottom: 12px; }
.empty { min-height: 100px; font-size: 14px; }
.task-foot { padding-top: 12px; min-height: 36px; }
.task-table {
  --task-columns: minmax(0, 1fr) minmax(115px, 20%) minmax(112px, 16%) 100px 74px 32px;
  --task-gap: clamp(7px, 1.1cqw, 17px);
  --task-pad: clamp(9px, 1.2cqw, 17px);
  border: 1px solid var(--line); border-radius: 14px;
}
.task-labels { display: grid; grid-template-columns: var(--task-columns); column-gap: var(--task-gap); padding: 14px var(--task-pad); color: var(--muted); font-size: 13px; background: var(--soft); border-radius: 14px 14px 0 0; }
@container dashboard (min-width: 730px) {
  .brief { grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: stretch; }
}
@container dashboard (min-width: 1110px) {
  .dash-sections:not(.short):has(.brief) .active-task-list { grid-column: 1 / 3; grid-row: 1; }
  .dash-sections:not(.short) .brief { grid-column: 3 / 4; grid-row: 1; grid-template-columns: minmax(0, 1fr); align-self: stretch; grid-template-rows: minmax(auto, 1fr) auto; max-height: 820px; }
}
@container active-tasks (max-width: 825px) {
  .task-table { --task-columns: minmax(0, 1fr) 18% 101px 104px 68px 32px; --task-gap: 7px; }
  .task-labels { font-size: 12.5px; }
}
@container active-tasks (max-width: 690px) {
  .task-controls { grid-template-columns: minmax(0, 1fr) auto; }
  .task-search { max-width: 264px; }
  .task-controls :deep([role=tab]) { font-size: 12px; padding-inline: 7px; }
}
@container active-tasks (max-width: 599px) {
  .task-table { --task-columns: auto minmax(0, 1fr) 56px 32px; }
  .task-labels { grid-template-columns: minmax(0, 1fr) 56px 32px; }
  .task-labels span:not(:first-child, :nth-child(3)) { display: none; }
}
@container active-tasks (max-width: 530px) {
  .task-controls { gap: 11px 5px; }
  h2 { grid-area: 1 / 1; font-size: 18px; }
  .task-search { width: 100%; max-width: none; grid-area: 2 / 1 / 3 / 3; }
  .task-queues { grid-area: 1 / 2; }
  .task-controls > .ui-segmented-control { grid-area: 3 / 1 / 4 / 3; display: grid; grid-template-columns: repeat(4, minmax(0, auto)); width: 100%; }
}
@container active-tasks (max-width: 384px) {
  .task-controls :deep([role=tab]) { padding-inline: 3px; font-size: 11.5px; }
  .task-controls :deep([role=tab] span) { text-wrap: balance; }
  .task-controls :deep([data-popover-trigger]) { font-size: 12px; padding-inline: 6px; }
}
@container active-tasks (max-width: 275px) {
  h2 { font-size: 16px; }
  .task-controls :deep([data-popover-trigger] .ui-icon) { display: none; }
}
</style>
