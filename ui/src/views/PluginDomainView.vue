<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiCallout, UiPageShell, UiSelect, UiSkeleton } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { projectIdFromRoute } from '@/lib/stackos/projectNavigation'
import { domainPage, isProjectPluginEnabled, type DomainSection } from '@/lib/stackos/pluginPage'
import { useStackOsCatalogStore } from '@/stores/plugins'
import LibraryBrowser from './library/LibraryBrowser.vue'
import type { LibraryQuery } from './library/viewModel'
import DomainWorkflows from './plugin-domain/DomainWorkflows.vue'
import { domainLocation, type DomainVisit } from './plugin-domain/viewModel'
import { catalogVisit } from './plugins/viewModel'
import { usePendingReturn } from './plugins/usePendingReturn'

const route = useRoute()
const router = useRouter()
const { projectId } = useProjectRouteScope(route)
const slug = computed(() => String(route.params.pluginSlug ?? ''))
const history = router.options.history
// Take the return before compact discovery. The workflow list may not mount
// until after the operator has chosen something else in the app.
const returning = usePendingReturn(history.location === route.fullPath ? history.state.domainVisit as DomainVisit | undefined : undefined)
if (returning.visit) history.replace(route.fullPath, { ...history.state, domainVisit: null })
const visit = catalogVisit(history.state.catalogOrigin, projectId.value, slug.value)
const origin = visit && visit.href === route.fullPath && history.location === visit.href &&
  (history.state.back === visit.path || (history.state.back === undefined && route.meta.catalogOrigin === visit)) ? visit : undefined
function back(event: MouseEvent, navigate: (event: MouseEvent) => unknown) {
  if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  if (!origin || origin.href !== route.fullPath || history.location !== origin.href) {
    navigate(event)
    return
  }
  event.preventDefault()
  router.back()
}
const catalog = useStackOsCatalogStore()
const plugin = computed(() => catalog.pluginProjectId === projectId.value
  ? catalog.plugins.find(item => item.slug === slug.value) : undefined)
const enabled = computed(() => plugin.value && isProjectPluginEnabled(plugin.value))
const page = computed(() => domainPage(plugin.value))
const domains = computed(() => catalog.enabledPlugins.filter(item => item.slug !== 'finance' && domainPage(item).sections.length)
  .map(item => ({ value: item.slug, label: item.name })))
const content = computed(() => page.value.sections.filter((section): section is 'saved' | 'files' => section !== 'workflows'))
const workflows = ref<InstanceType<typeof DomainWorkflows>>()
const readers = ref<InstanceType<typeof LibraryBrowser>[]>([])
const queries = ref<Record<string, Partial<LibraryQuery>>>({})
const selected = ref('')
const labels = { workflows: 'Workflows', saved: 'Saved information', files: 'Files' }
const tabs = computed(() => page.value.sections.map(key => ({ key, label: labels[key] })))
const section = computed(() => tabs.value.find(tab => tab.key === selected.value)?.key ?? tabs.value[0]?.key)
const checking = ref(true)
const loading = computed(() => checking.value || workflows.value?.loading || readers.value.some(reader => reader.loading))
const initialized = ref(false)
const acceptedScope = ref<() => boolean>(() => false)
const error = computed(() => catalog.pluginError ?? workflows.value?.error)
const pending = computed(() => checking.value && !initialized.value)
let generation = 0

function changeDomain(next: string | number | null) {
  if (typeof next === 'string' && domains.value.some(item => item.value === next)) {
    void router.push(domainLocation(projectId.value, next))
  }
}
function update(kind: DomainSection, patch: Partial<LibraryQuery>) {
  queries.value[kind] = { ...queries.value[kind], ...patch }
  if (patch.type !== undefined) void nextTick(() => readers.value.forEach(reader => reader.checkSelection()))
}

async function load(id = projectId.value) {
  const current = ++generation
  const mounted = [...readers.value]
  const list = workflows.value
  if (!Number.isSafeInteger(id) || id <= 0) { checking.value = false; returning.cancel(); return }
  checking.value = true
  const ready = await catalog.refreshPlugins(id)
  if (current !== generation) return
  checking.value = false
  initialized.value = true
  if (!ready || !enabled.value) {
    returning.cancel()
    if (!enabled.value) queries.value = {}
    return
  }
  if (!acceptedScope.value()) queries.value = {}
  acceptedScope.value = catalog.capturePluginScope(id, slug.value)
  await nextTick()
  if (current !== generation) return
  if (!workflows.value) returning.cancel()
  // Mounted sections own the initial reads and their independent recovery.
  if (list && list === workflows.value) void list.refresh()
  for (const reader of readers.value) if (mounted.includes(reader)) void reader.refresh()
}

function enter(id: number) {
  queries.value = {}
  selected.value = ''
  initialized.value = false
  void load(id)
}
const domainRoute = route.matched[route.matched.length - 1]
const remove = router.afterEach((to, from, failure) => {
  if (failure) return
  if (to.fullPath !== from.fullPath) returning.cancel()
  if (origin && catalog.pluginScopeId(projectId.value, origin.slug) === origin.scopeId &&
      from.fullPath === origin.href && to.fullPath === origin.path && history.location === origin.path) {
    to.meta.catalogReturn = origin
  }
  if (!domainRoute || !to.matched.includes(domainRoute)) { generation++; return }
  const next = projectIdFromRoute(to) ?? Number.NaN
  if (next !== projectIdFromRoute(from) || to.params.pluginSlug !== from.params.pluginSlug) enter(next)
})
enter(projectId.value)
onBeforeUnmount(() => { generation++; remove() })
</script>

<template>
  <UiPageShell class="domain-page">
    <RouterLink
      v-slot="{ href, navigate }"
      :to="origin && origin.href === route.fullPath ? origin.path : `/projects/${projectId}/plugins`"
      replace
      custom
    >
      <UiButton
        variant="link"
        size="sm"
        icon-left="chevron-left"
        :href="href"
        @click="back($event, navigate)"
      >Back to Plugins</UiButton>
    </RouterLink>
    <ProjectPageHeader
      :project-id="projectId"
      :title="plugin?.name ?? (pending ? 'Domain' : 'Plugin unavailable')"
      :description="enabled ? page.description : undefined"
    >
      <template #actions>
        <UiSelect
          v-if="enabled && page.sections.length && domains.some(domain => domain.value === slug)"
          class="domain-select"
          :model-value="slug"
          :options="domains"
          aria-label="Switch plugin domain"
          @update:model-value="changeDomain"
        />
        <UiButton
          icon-left="refresh"
          icon-only
          title="Refresh domain"
          aria-label="Refresh domain"
          :loading="loading"
          @click="load()"
        />
      </template>
    </ProjectPageHeader>
    <div
      data-domain-status
      class="text-sm text-fg-muted"
      role="status"
    >
      <details v-if="error && enabled">
        <summary class="focus-ring cursor-pointer rounded-sm">
          Domain reads need refresh
        </summary>
        <UiCallout
          tone="warning"
          class="mt-2"
        >
          {{ error }} <UiButton
            size="sm"
            @click="load()"
          >
            Retry
          </UiButton>
        </UiCallout>
      </details>
      <span
        v-else
        class="sr-only"
      >{{ loading ? initialized ? 'Refreshing domain…' : 'Loading domain…' : error ? 'Domain read failed.' : '' }}</span>
    </div>
    <div
      v-if="pending"
      aria-label="Loading domain"
      aria-busy="true"
      class="domain-surface grid gap-5"
    >
      <UiSkeleton
        width="14rem"
        :height="36"
      />
      <UiSkeleton
        width="9rem"
        :height="20"
      />
      <UiSkeleton
        v-for="row in 3"
        :key="row"
        :lines="2"
      />
    </div>
    <UiCallout
      v-else-if="error && !enabled"
      tone="danger"
    >
      {{ error }} <UiButton
        size="sm"
        @click="load()"
      >
        Retry
      </UiButton>
    </UiCallout>
    <UiCallout
      v-else-if="!enabled"
      tone="neutral"
    >
      {{ plugin ? 'This plugin is disabled for this project.' : 'This plugin is unavailable for this project.' }}
      <RouterLink
        class="focus-ring ml-2"
        :to="`/projects/${projectId}/library`"
      >Open Library</RouterLink>
    </UiCallout>
    <UiCallout
      v-else-if="!acceptedScope()"
      tone="warning"
    >
      Refresh this domain to check access.
      <UiButton
        size="sm"
        @click="load()"
      >
        Retry
      </UiButton>
    </UiCallout>
    <template v-else-if="page.sections.length">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <TabBar
          :tabs="tabs"
          :active-key="section ?? ''"
          aria-label="Domain sections"
          @change="selected = $event"
        />
        <RouterLink
          v-if="section === 'workflows' && !error"
          v-slot="{ href, navigate }"
          :to="`/projects/${projectId}/setup`"
          custom
        >
          <UiButton
            :href="href"
            icon-left="settings"
            @click="navigate"
          >Project setup</UiButton>
        </RouterLink>
      </div>
      <div
        v-if="page.sections.includes('workflows')"
        v-show="section === 'workflows'"
        role="tabpanel"
        aria-labelledby="cs-tab-workflows"
      >
        <DomainWorkflows
          ref="workflows"
          :key="`${projectId}:${slug}`"
          :project-id="projectId"
          :slug="slug"
          :returning="returning"
        />
      </div>
      <div
        v-for="kind in content"
        v-show="section === kind"
        :key="`${projectId}:${slug}:${kind}`"
        role="tabpanel"
        :aria-labelledby="`cs-tab-${kind}`"
      >
        <LibraryBrowser
          ref="readers"
          :project-id="projectId"
          :query="{ type: '', item: '', ...queries[kind], tab: kind, plugin: slug }"
          domain
          @update="update(kind, $event)"
        />
      </div>
    </template>
    <div
      v-else
      class="domain-surface grid gap-3"
    >
      <h2 class="t-h2">
        Services and saved work
      </h2>
      <p>Find this plugin's services in setup and its saved information and files in Library.</p>
      <div class="flex flex-wrap gap-4">
        <RouterLink
          class="focus-ring"
          :to="`/projects/${projectId}/connections?section=services`"
        >Manage connections</RouterLink>
        <RouterLink
          class="focus-ring"
          :to="{ path: `/projects/${projectId}/plugins`, query: { plugin: slug } }"
        >Browse services</RouterLink>
        <RouterLink
          class="focus-ring"
          :to="{ path: `/projects/${projectId}/library`, query: { tab: 'saved', plugin: slug } }"
        >Saved information</RouterLink>
        <RouterLink
          class="focus-ring"
          :to="{ path: `/projects/${projectId}/library`, query: { tab: 'files', plugin: slug } }"
        >Files</RouterLink>
      </div>
    </div>
  </UiPageShell>
</template>

<style scoped>
.domain-page > .ui-button { color: var(--muted); margin-bottom: -5px; }
.domain-page :deep(.ui-page-header h1) { white-space: normal; overflow-wrap: anywhere; }
.domain-select { width: min(100%, 200px); }
.domain-surface { padding: var(--inset); border-radius: var(--radius); background: var(--panel); }
.domain-surface a { color: var(--teal); min-height: 30px; }
[data-domain-status]:not(:has(details)) { position: absolute; margin: 0; }
</style>
