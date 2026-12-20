<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ProjectOrder from '@/components/ProjectOrder.vue'
import { UiButton, UiIconButton, UiEmptyState, UiIcon, UiInput, UiLoadingState, UiPageHeader, UiPageShell, UiSegmentedControl, UiSelect } from '@/components/ui'
import { trackerStatus } from '@/design/status'
import { GETTING_STARTED_URL } from '@/lib/externalLinks'
import { formatAbsoluteDateTime, formatRelativeDateTime } from '@/lib/stackos/time'
import type { TrackerStatus } from '@/lib/task-tracker/types'
import { useProjectsStore } from '@/stores/projects'
import { ticketStatuses, ticketWorkUrl } from './ticketOverview'
import { useHomePortfolioInsights } from './useHomePortfolioInsights'
import ProjectWorkCounts from './ProjectWorkCounts.vue'

defineEmits<{ rename: [id: number]; delete: [id: number] }>()
const projects = useProjectsStore()
const portfolio = useHomePortfolioInsights(true)
const route = useRoute()
const history = useRouter().options.history
const directory = ref<HTMLElement>()
type DirectoryVisit = {
  path: string; group: string; search: string; sort: string; status: TrackerStatus | ''; limit: number
  href: string; x: number; y: number
}
const previous = history.state?.projectDirectory as DirectoryVisit | undefined
const origin = previous?.path === route.fullPath ? previous : undefined
const group = ref(origin?.group ?? 'active')
const search = ref(origin?.search ?? '')
const sort = ref(origin?.sort ?? 'order')
const status = ref<TrackerStatus | ''>(origin?.status ?? '')
const limit = ref(origin?.limit ?? 50)
const term = computed(() => search.value.trim().toLocaleLowerCase())
const facts = computed(() => new Map(portfolio.items.value.map(row => [row.id, row])))
const activityOrder = computed(() => new Map(portfolio.items.value.map((row, i) => [row.id, i])))
const pending = computed(() => portfolio.loading.value || projects.loading)
const busy = computed(() => pending.value || projects.managementPending)
const live = computed(() => projects.items.filter(p => p.is_active))
const groups = computed(() => [
  { key: 'active', label: 'Active', count: live.value.length },
  { key: 'archived', label: 'Archived', count: projects.items.length - live.value.length },
  { key: 'all', label: 'All', count: projects.items.length },
].map(item => ({ ...item, label: projects.catalogComplete ? item.label + ' ' + item.count : item.label })))
const warnings = computed(() => {
  const messages = [projects.error, portfolio.error.value].filter(Boolean)
  if (!messages.length && !busy.value && (!projects.catalogComplete || projects.items.length !== facts.value.size
    || projects.items.some(p => !facts.value.has(p.id))
    || portfolio.total.value !== null && portfolio.total.value !== facts.value.size))
    messages.push('The directory and recorded work cover different projects. Refresh before reordering.')
  return messages.join(' ')
})
const filtered = computed(() => {
  const rows = projects.items.filter(project => {
    const work = facts.value.get(project.id)
    return (group.value === 'all' || project.is_active === (group.value === 'active'))
      && (!status.value || Boolean(work?.ticket_counts[status.value]))
      && (!term.value || [project.name, project.slug, project.domain, work?.latest_task?.title]
        .some(value => value?.toLocaleLowerCase().includes(term.value)))
  })
  if (sort.value === 'name') rows.sort((left, right) => left.name.localeCompare(right.name))
  if (sort.value === 'recent') rows.sort((left, right) =>
    (activityOrder.value.get(left.id) ?? Infinity) - (activityOrder.value.get(right.id) ?? Infinity))
  return rows
})
const visible = computed(() => filtered.value.slice(0, limit.value))
const ordered = computed(() => group.value === 'active' && !term.value && !status.value
  && sort.value === 'order' && visible.value.length === live.value.length)
const available = computed(() => projects.items.length || !pending.value)
const statuses = [{ value: '', label: 'All ticket statuses' },
  ...ticketStatuses.map(value => ({ value, label: trackerStatus[value].label }))]
const sorts = [
  { value: 'order', label: 'Project order' }, { value: 'recent', label: 'Recent activity' }, { value: 'name', label: 'Name' },
]
const description = computed(() => group.value === 'archived' ? 'Review archived projects and their recorded work.'
  : ordered.value && !warnings.value ? 'Drag a project or use the arrows to change its position in the switcher.'
    : 'Open a project or select a ticket count to see the work behind it.')
function reset() {
  group.value = 'active'
  search.value = ''
  status.value = ''
  sort.value = 'order'
  limit.value = Math.max(50, projects.items.length)
}
async function refresh() {
  if (!portfolio.loading.value) await Promise.all([projects.loadAll(), portfolio.load()])
}
// Save only controls and location on this visit. Back must recheck the data
// and find the original link by identity, never by its former screen position.
function remember(event: MouseEvent) {
  if (event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  const href = event.target instanceof Element && event.target.closest('a')?.getAttribute('href')
  if (!href || history.location !== route.fullPath) return
  const projectDirectory: DirectoryVisit = {
    path: route.fullPath, group: group.value, search: search.value, sort: sort.value, status: status.value,
    limit: limit.value, href, x: window.scrollX, y: window.scrollY,
  }
  history.replace(route.fullPath, { ...history.state, projectDirectory })
}
onMounted(async () => {
  const initialFocus = document.activeElement
  await refresh()
  if (!origin) return
  await nextTick()
  if (!directory.value || route.fullPath !== origin.path ||
    (document.activeElement !== initialFocus && document.activeElement !== document.body)) return
  const link = [...directory.value.querySelectorAll('a')].find(link => link.getAttribute('href') === origin.href)
  const target = link ?? directory.value.querySelector<HTMLInputElement>('input[type=search]')
  target?.focus({ preventScroll: true })
  window.scrollTo(link ? origin.x : 0, link ? origin.y : 0)
})
</script>

<template>
  <UiPageShell>
    <UiPageHeader
      title="Projects"
      :description="description"
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          aria-label="Refresh projects"
          title="Refresh projects"
          :disabled="busy"
          :loading="pending"
          @click="refresh"
        >
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiButton
          v-if="!ordered && live.length > 1 && group !== 'archived'"
          icon-left="chevron-up-down"
          @click="reset"
        >
          Show project order
        </UiButton>
      </template>
    </UiPageHeader>
    <section
      ref="directory"
      class="portfolio"
      aria-label="Projects"
      @click.capture="remember"
    >
      <div class="panel-head">
        <UiSegmentedControl
          :model-value="group"
          :options="groups"
          label="Project state"
          @update:model-value="group = String($event)"
        />
        <div class="filters">
          <UiInput
            v-model="search"
            aria-label="Search projects"
            type="search"
            placeholder="Search projects"
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="size-4"
              />
            </template>
          </UiInput>
          <UiSelect
            v-model="status"
            :options="statuses"
            aria-label="Ticket status"
          />
          <UiSelect
            v-model="sort"
            :options="sorts"
            aria-label="Sort projects"
          />
          <UiButton
            variant="ghost"
            aria-label="Clear filters"
            :disabled="!status && !search"
            @click="search = ''; status = ''"
          >
            Clear
          </UiButton>
        </div>
      </div>
      <div
        v-if="warnings"
        class="notice"
        role="alert"
      >
        <span>{{ warnings }} {{ portfolio.items.value.length && portfolio.error.value ? 'Previously loaded work is shown.' : '' }}</span>
        <UiButton
          :disabled="busy"
          @click="refresh"
        >
          Try again
        </UiButton>
      </div>
      <div
        v-if="busy && (projects.items.length || projects.managementPending)"
        class="sr-only"
      >
        <UiLoadingState
          inline
          :label="projects.managementPending ? 'Updating projects…' : 'Refreshing projects…'"
        />
      </div>
      <UiLoadingState
        v-if="!available"
        label="Loading projects…"
        size="lg"
      />
      <UiEmptyState
        v-else-if="!projects.items.length && !warnings"
        title="Ready for your first project"
        description="Open a project folder in your AI tool and ask the agent to connect it to StackOS."
        icon="folder"
      >
        <template #actions>
          <UiButton
            :href="GETTING_STARTED_URL"
            target="_blank"
            rel="noopener noreferrer"
          >
            Open getting started
          </UiButton>
        </template>
      </UiEmptyState>
      <UiEmptyState
        v-else-if="!visible.length && !warnings && !pending"
        :title="group === 'archived' && !term && !status ? 'No archived projects' : 'No projects match these filters'"
        description="Try another group or search."
      >
        <template #actions>
          <UiButton @click="reset">
            Show active projects
          </UiButton>
        </template>
      </UiEmptyState>
      <template v-else-if="visible.length">
        <div
          class="labels"
          :class="{ ordered: ordered && visible.length > 1 }"
        >
          <span>Project</span><span>Latest tracked work</span><span>Tickets</span>
          <button
            v-for="key in ticketStatuses"
            :key="key"
            type="button"
            class="focus-ring-inset"
            :aria-pressed="status === key"
            :aria-label="'Filter by ' + trackerStatus[key].label + ' tickets'"
            @click="status = status === key ? '' : key"
          >
            {{ trackerStatus[key].label }}
          </button>
        </div>
        <ProjectOrder
          :items="visible"
          :ordered="ordered"
          :disabled="busy || !!warnings"
          @move="projects.moveProject"
          @rename="$emit('rename', $event)"
          @delete="$emit('delete', $event)"
        >
          <template #default="{ project }">
            <div class="portfolio-row">
              <RouterLink
                :to="'/projects/' + project.id"
                class="project-name focus-ring"
                :title="'Open ' + project.name + ' Home'"
              >
                <span class="symbol"><UiIcon
                  name="folder"
                  class="size-5"
                /></span>
                <span class="min-w-0">
                  <strong>{{ project.name }}</strong>
                  <small class="truncate">{{ project.is_active ? '' : 'Archived · ' }}{{ project.slug }}</small>
                </span>
              </RouterLink>
              <div
                v-if="project.cleanup_json"
                class="recent"
              >
                <button
                  class="focus-ring text-fg-link"
                  type="button"
                  :disabled="busy"
                  @click="$emit('delete', project.id)"
                >
                  Retry cleanup
                </button>
                <small>Cleanup incomplete</small>
              </div>
              <div
                v-else-if="facts.get(project.id)?.latest_task"
                class="recent"
              >
                <RouterLink
                  class="focus-ring"
                  :to="{ path: ticketWorkUrl(project.id), query: { detail: facts.get(project.id)!.latest_task!.key } }"
                >
                  {{ facts.get(project.id)!.latest_task!.title }}
                </RouterLink>
                <small :title="formatAbsoluteDateTime(facts.get(project.id)!.latest_task!.updated_at)">
                  {{ trackerStatus[facts.get(project.id)!.latest_task!.status as TrackerStatus]?.label ?? facts.get(project.id)!.latest_task!.status }}
                  · {{ formatRelativeDateTime(facts.get(project.id)!.latest_task!.updated_at) }}
                </small>
              </div>
              <span
                v-else-if="facts.has(project.id)"
                class="recent text-fg-muted"
              >{{ facts.get(project.id)?.ticket_count ? 'No recent work' : 'No tracked work' }}</span>
              <UiLoadingState
                v-else-if="pending"
                size="sm"
                inline
                label="Loading work…"
              />
              <span
                v-else
                class="text-fg-muted"
              >Work unavailable</span>
              <ProjectWorkCounts
                v-if="facts.has(project.id)"
                :facts="facts.get(project.id)!"
                :name="project.name"
                :filter="status"
              />
            </div>
          </template>
        </ProjectOrder>
        <div class="panel-head text-[13px] text-fg-muted">
          <span role="status">{{ visible.length }} {{ visible.length === 1 ? 'project' : 'projects' }}<template v-if="filtered.length > visible.length"> of {{ filtered.length }}</template></span>
          <UiButton
            v-if="filtered.length > visible.length"
            icon-right="chevron-down"
            @click="limit += 50"
          >
            Load more projects
          </UiButton>
          <UiButton
            v-if="status"
            size="sm"
            @click="status = ''"
          >
            Clear ticket status filter
          </UiButton>
        </div>
      </template>
    </section>
  </UiPageShell>
</template>

<style scoped>
.portfolio { container-type: inline-size; background: var(--panel); border-radius: var(--radius); }
.panel-head, .filters, .notice { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.panel-head, .notice { padding: var(--inset); justify-content: space-between; }
.filters { min-width: 0; flex: 1 1 610px; justify-content: flex-end; gap: 8px; }
.filters > :not(button) { flex: 1 1 142px; max-width: 196px; min-width: 0; }
.notice { color: var(--amber); background: var(--amber-bg); overflow-wrap: anywhere; }
.labels, .portfolio-row { display: grid; grid-template-columns: minmax(0,1.9fr) minmax(0,2.6fr) minmax(58px,.64fr) repeat(7,minmax(58px,.75fr)); column-gap: 5px; align-items: center; padding-block: 16px; font-size: 13px; }
.labels { padding: 6px calc(var(--inset) + 40px) 11px var(--inset); color: var(--faint); font-size: 12.5px; line-height: 1.25; }
.labels.ordered { padding-inline: 40px 120px; }
.labels span:nth-child(3), .labels button { text-align: center; font-weight: 470; }
.labels button { border-radius: 12px; padding: 4px; min-height: 36px; }
.labels button:hover, .labels button[aria-pressed=true], .project-name:hover strong, .recent a:hover { color: var(--accent); }
.project-name, .recent { padding-right: 12px; min-width: 0; overflow-wrap: anywhere; }
.project-name { display: flex; align-items: center; gap: 10px; }
.project-name strong { display: block; font-size: 15px; font-weight: 575; }
.project-name small, .recent small { display: block; margin-top: 3px; font-size: 12px; color: var(--muted); }
.recent a { line-height: 1.4; font-size: 14px; }
.symbol { display: inline-grid; place-items: center; width: 36px; height: 36px; border-radius: 12px; flex: none; background: var(--soft); }
@container (max-width: 1040px) {
  .portfolio-row { gap: 11px 8px; display: flex; flex-wrap: wrap; padding-block: 0; }
  .labels { display: none; }
  .project-name { flex: 1 1 36%; }
  .recent { flex: 1 1 56%; }
  .filters { justify-content: flex-start; }
}
@container (max-width: 650px) {
  .project-name, .recent { flex: 1 1 100%; }
  .portfolio-row { gap: 7px; }
  .filters > :not(button) { max-width: 100%; }
}
@container (max-width: 400px) {
  .symbol { display: none; }
  :deep(.ui-segmented-control button) { font-size: 11.5px; padding-inline: 8px; }
}
</style>
