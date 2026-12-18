<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId } from 'vue'
import { useRouter } from 'vue-router'
import { UiButton, UiDialog, UiIcon, UiInput, UiLoadingState, UiSidePanel, UiToast } from '@/components/ui'
import { useActiveTasks } from '@/composables/useActiveTasks'
import { taskDeliveryState } from '@/lib/task-tracker/delivery'
import { projectsPage } from '@/lib/stackos/appNavigation'
import type { StackOsNavSection } from '@/lib/stackos/nav'
import { useProjectsStore } from '@/stores/projects'
import { useToastsStore } from '@/stores/toasts'

const props = defineProps<{
  mode: 'search' | 'attention'
  projectId: number | null
  sections: StackOsNavSection[]
  loading: boolean
  error: string | null
}>()
const emit = defineEmits<{ close: []; plugins: [retry?: boolean] }>()
const router = useRouter()
const projects = useProjectsStore()
const toasts = useToastsStore()
const { items, loading: tasksLoading, error: taskError, refresh } = useActiveTasks(null)
const search = props.mode === 'search'
const query = ref('')
const cursor = ref(0)
const results = ref<HTMLElement>()
const listId = useId()
const pending = computed(() => tasksLoading.value || (search && (projects.loading || props.loading)))
const issues = computed(() => [
  { error: taskError.value, action: () => refresh(), label: 'tasks' },
  { error: search && projects.error, action: () => projects.loadAll(), label: 'projects' },
  { error: search && props.error, action: () => emit('plugins', true), label: 'plugins' },
].filter(issue => issue.error))

onMounted(() => {
  if (search) {
    if (!projects.catalogComplete) void projects.loadAll()
    if (props.projectId) emit('plugins')
  }
})

const choices = computed(() => {
  const q = query.value.trim().toLocaleLowerCase()
  const matches = (...values: string[]) => values.some(value => value.toLocaleLowerCase().includes(q))
  const tasks = items.value.flatMap(task => {
    const delivery = taskDeliveryState(task)
    if (search ? !matches(task.title, task.key, '#' + task.id, task.project.name) : delivery?.status !== 'stopped') return []
    return [{
      key: 'task:' + task.id, title: task.title, icon: search ? 'tasks' : 'pause',
      scope: '#' + task.id + ' · ' + task.project.name + (search ? '' : ' · Stopped'),
      to: '/projects/' + task.project_id + '/tasks?view=graph&task=' + encodeURIComponent(task.key),
      reason: search ? '' : delivery?.reason ?? '',
    }]
  })
  if (!search) return tasks
  const pages = props.sections.flatMap(section => {
    const scope = section.label || 'Project'
    const links = section.key === 'app' ? [...section.items, projectsPage] : section.items
    return links.filter(item => matches(item.label, item.key, scope)).map(item => ({
      key: 'page:' + item.key, title: item.label, icon: item.icon, scope, to: item.to, reason: '',
    }))
  })
  const names = projects.items.filter(project => project.is_active && matches(project.name, project.slug)).map(project => ({
    key: 'project:' + project.id, title: project.name, icon: 'folder', scope: 'Project · ' + project.slug,
    to: '/projects/' + project.id, reason: '',
  }))
  return [...pages, ...names, ...tasks]
})

const selected = computed(() => Math.max(0, Math.min(cursor.value, choices.value.length - 1)))
function updateQuery(value: string | number | null) {
  query.value = String(value ?? '')
  cursor.value = 0
  void nextTick(() => results.value?.firstElementChild?.scrollIntoView?.({ block: 'nearest' }))
}
function step(delta: number) {
  cursor.value = Math.max(0, Math.min(selected.value + delta, choices.value.length - 1))
  results.value?.children[selected.value]?.scrollIntoView?.({ block: 'nearest' })
}
function navigate(to?: string) {
  if (!to) return
  if (router.currentRoute.value.fullPath === to) emit('close')
  else void router.push(to)
}
</script>

<template>
  <component
    :is="search ? UiDialog : UiSidePanel"
    :model-value="true"
    :title="search ? 'Search StackOS' : 'Needs attention'"
    v-bind="search ? { layout: 'detail', detailHeight: '580px' } : {}"
    @close="emit('close')"
  >
    <div
      v-if="search"
      class="search-toolbar sticky top-0 z-sticky"
    >
      <UiInput
        type="search"
        aria-label="Page, project or active task"
        placeholder="Page, project or task"
        role="combobox"
        aria-autocomplete="list"
        :aria-controls="listId"
        :aria-expanded="true"
        :aria-activedescendant="choices.length ? listId + '-' + selected : undefined"
        data-autofocus
        :model-value="query"
        @update:model-value="updateQuery"
        @keydown.down.prevent="step(1)"
        @keydown.up.prevent="step(-1)"
        @keydown.enter.prevent="navigate(choices[selected]?.to)"
      >
        <template #prefix>
          <UiIcon
            name="search"
            class="size-4"
          />
        </template>
      </UiInput>
    </div>
    <div
      v-if="!search && toasts.items.length"
      class="mb-4 grid gap-2"
    >
      <UiToast
        v-for="item in toasts.items"
        :key="item.id"
        :tone="item.kind === 'error' ? 'danger' : item.kind"
        :title="item.title"
        :description="item.detail"
        :annotation="item.annotation"
        :action-label="item.actionLabel"
        @action="item.onAction?.()"
        @dismiss="toasts.dismiss(item.id)"
      />
    </div>
    <div
      v-for="issue in issues"
      :key="issue.label"
      role="alert"
      class="mb-2 text-sm text-danger-fg"
    >
      {{ issue.error }}
      <UiButton
        size="sm"
        :disabled="pending"
        @click="issue.action()"
      >
        Retry {{ issue.label }}
      </UiButton>
    </div>
    <div
      :id="listId"
      ref="results"
      :role="search ? 'listbox' : undefined"
      :aria-label="search ? 'Search results' : undefined"
      class="result-list"
    >
      <button
        v-for="(item, index) in choices"
        :id="listId + '-' + index"
        :key="item.key"
        type="button"
        :role="search ? 'option' : undefined"
        :tabindex="search ? -1 : 0"
        :aria-selected="search ? index === selected : undefined"
        class="focus-ring-inset"
        @mousedown.prevent
        @click="navigate(item.to)"
      >
        <UiIcon
          :name="item.icon"
          class="size-5"
        />
        <span class="min-w-0 flex-1">
          {{ item.title }}
          <small>{{ item.scope }}</small>
          <small v-if="item.reason">{{ item.reason }}</small>
        </span>
        <UiIcon
          name="chevron-right"
          class="size-4"
        />
      </button>
    </div>
    <UiLoadingState
      v-if="pending"
      :inline="!!choices.length"
      :label="search ? 'Loading results…' : 'Checking stopped tasks…'"
    />
    <p
      v-else-if="!choices.length && !issues.length && (search || !toasts.items.length)"
      role="status"
      class="py-5 text-fg-muted"
    >
      {{ search ? 'No matches. Try a task number or part of a project name.' : 'No stopped tasks or current notifications.' }}
    </p>
    <template #footer>
      <span
        v-if="search"
        class="mr-auto text-xs text-fg-muted"
      >↑ ↓ to move · Return to open</span>
      <UiButton @click="emit('close')">
        Close
      </UiButton>
    </template>
  </component>
</template>

<style scoped>
.search-toolbar { padding-bottom: 12px; background: var(--panel); }
.result-list [role=option] { scroll-margin-block-start: 52px; }
.result-list { display: grid; gap: 4px; }
.result-list button { display: flex; width: 100%; text-align: left; padding: 12px; align-items: center; gap: 12px; border-radius: 12px; overflow-wrap: anywhere; font-weight: 515; }
.result-list button:is([aria-selected=true], :hover) { background: var(--soft); }
.result-list small { display: block; color: var(--muted); font-size: 12px; margin-top: 3px; font-weight: 445; }
</style>
