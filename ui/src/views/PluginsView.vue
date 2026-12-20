<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import TabBar from '@/components/TabBar.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import { UiButton, UiIconButton, UiCallout, UiEmptyState, UiIcon, UiInput, UiLoadingState, UiPageShell, UiSelect, UiSwitch } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { isProjectPluginEnabled } from '@/lib/stackos/pluginPage'
import { useStackOsCatalogStore } from '@/stores/plugins'
import CatalogTable from './plugins/CatalogTable.vue'
import {
  buildPluginDirectory, buildProviderDirectory, catalogVisit, filterAndSortPlugins, filterAndSortProviders, pluginHref, type CatalogSort,
} from './plugins/viewModel'
import { useIntegrationAvailability } from './plugins/useIntegrationAvailability'
import { usePendingReturn } from './plugins/usePendingReturn'

const catalog = useStackOsCatalogStore()
const {
  plugins, providers, actions, capabilities, catalogLoading: loading, catalogError: error, catalogReadAt,
} = storeToRefs(catalog)
const route = useRoute()
const router = useRouter()
const history = router.options.history
const { projectId } = useProjectRouteScope(route)
const loaded = computed(() => catalog.catalogLoaded && projectId.value === catalog.pluginProjectId)
const connectionsHref = computed(() => `/projects/${projectId.value}/connections?section=services`)
const inventory = useIntegrationAvailability()
const { items: integrations, loading: checking, error: availabilityError, readAt } = inventory
const search = ref('')
const filters = ref<HTMLElement>()
const sort = ref<CatalogSort>('name')
const only = ref(false)
const servicePluginSlug = ref(typeof route.query.plugin === 'string' ? route.query.plugin : '')
const services = ref(!!servicePluginSlug.value)
const table = ref<InstanceType<typeof CatalogTable>>()
const context = shallowRef<{
  projectId: number; search: string; sort: CatalogSort; only: boolean; scroll: number; top: number
  slug: string; trigger: string; current: () => boolean
}>()
const viewOptions = [{ key: 'plugins', label: 'Plugins' }, { key: 'providers', label: 'Services' }]
const sortOptions = [{ value: 'name', label: 'Name' }, { value: 'actions', label: 'Most actions' }]
const pluginItems = computed(() =>
  buildPluginDirectory(plugins.value, providers.value, actions.value, capabilities.value, integrations.value),
)
const providerItems = computed(() => buildProviderDirectory(pluginItems.value))
const scopeOptions = computed(() => [
  { value: '', label: 'All plugins' },
  ...pluginItems.value.filter(item => item.providers.length || item.plugin.slug === servicePluginSlug.value)
    .map(({ plugin }) => ({ value: plugin.slug, label: plugin.name })),
])
const visiblePlugins = computed(() => filterAndSortPlugins(
  pluginItems.value.filter(item => !only.value || isProjectPluginEnabled(item.plugin)), search.value, sort.value,
))
const available = new Set(['ready_no_connection_required', 'connected', 'partially_available', 'available'])
const visibleProviders = computed(() => filterAndSortProviders(
  providerItems.value.filter(item => (!servicePluginSlug.value || item.plugin.slug === servicePluginSlug.value)
    && (!only.value || available.has(item.availability?.state ?? ''))), search.value, sort.value,
))
const filtered = computed(() => !!(search.value.trim() || servicePluginSlug.value || only.value))
const count = computed(() => services.value ? visibleProviders.value.length : visiblePlugins.value.length)
const total = computed(() => services.value ? providerItems.value.length : pluginItems.value.length)
const awaitingAvailability = computed(() => services.value && only.value && !readAt.value && (checking.value || availabilityError.value))
const onlyLabel = computed(() => services.value ? 'Available only' : 'Enabled only')

function clear() {
  search.value = ''
  servicePluginSlug.value = ''
  only.value = false
}
function clearFilters() {
  clear()
  filters.value?.querySelector('input')?.focus()
}
async function setView(key: string) {
  const target = key === 'providers'
  if (target === services.value) return
  const previous = context.value
  context.value = undefined
  clear()
  services.value = target
  if (!previous || target || previous.projectId !== projectId.value || !previous.current()) {
    if (previous) sort.value = 'name'
    table.value?.resetScroll()
    return
  }
  search.value = previous.search
  only.value = previous.only
  sort.value = previous.sort
  await nextTick()
  if (!active || !previous.current() || services.value) return
  table.value?.restore(previous)
  if (window.scrollY !== previous.top) window.scrollTo(0, previous.top)
}
function showServices(slug: string, trigger: string, scroll: number) {
  context.value = {
    projectId: projectId.value, search: search.value, sort: sort.value, only: only.value, scroll, top: window.scrollY, slug, trigger,
    current: catalog.capturePluginScope(projectId.value, slug),
  }
  clear()
  services.value = true
  servicePluginSlug.value = slug
  table.value?.resetScroll()
}

function open(event: MouseEvent, href: string) {
  if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  void router.push(href)
}
const returning = usePendingReturn(catalogVisit(route.meta.catalogReturn, projectId.value))
// Record a successful directory → domain transition before Vue unmounts the
// table. A drawer already owns a visit, which the shell reuses for this push.
const remove = router.afterEach((to, from, failure) => {
  if (!failure && to.fullPath !== from.fullPath) returning.cancel()
  if (failure || history.location !== to.fullPath || from.path !== `/projects/${projectId.value}/plugins`) return
  const plugin = plugins.value.find(row => row.slug === to.params.pluginSlug && pluginHref(projectId.value, row) === to.fullPath)
  if (!plugin) return
  const position = table.value?.capture(plugin.slug)
  const scopeId = catalog.pluginScopeId(projectId.value, plugin.slug)
  if (!position || !scopeId) return
  const catalogOrigin = {
    ...position, scopeId, path: from.fullPath, href: to.fullPath, projectId: projectId.value, pluginId: plugin.id, slug: plugin.slug,
    search: search.value, sort: sort.value, only: only.value,
  }
  to.meta.catalogOrigin = catalogOrigin
  history.replace(to.fullPath, { ...history.state, catalogOrigin })
})
onBeforeUnmount(remove)

async function restoreDirectory() {
  const visit = returning.visit
  if (!visit || !active || visit.path !== route.fullPath || history.location !== visit.path || !loaded.value) return
  const current = () => active && returning.visit === visit && history.location === visit.path &&
    catalog.pluginScopeId(projectId.value, visit.slug) === visit.scopeId
  if (!current()) return
  if (!plugins.value.some(row => row.id === visit.pluginId && row.slug === visit.slug && pluginHref(projectId.value, row) === visit.href)) return
  services.value = false
  servicePluginSlug.value = ''
  search.value = visit.search
  sort.value = visit.sort
  only.value = visit.only
  await nextTick()
  if (!current()) return
  returning.cancel()
  table.value?.restore(visit)
}

let active = true
function captureOwners(id: number) {
  const owners = new Map(catalog.enabledPlugins.map(plugin => [plugin.slug, catalog.capturePluginScope(id, plugin.slug)]))
  return (slug: string) => !!owners.get(slug)?.()
}
function checkAvailability(id: number, owners = captureOwners(id)) {
  const scope = catalog.capturePluginScope(id)
  return inventory.refresh(id, () => active && scope() && catalog.pluginProjectId === id && projectId.value === id, owners)
}
async function loadDirectory(id: number) {
  const cold = catalog.pluginProjectId !== id
  const read = catalog.refresh(id)
  // Join the store's initial discovery before asking integration.list to
  // inspect the same local metadata. Warm checks remain independent.
  if (cold) {
    const scope = catalog.capturePluginScope(id)
    const ready = await catalog.refreshPlugins(id, { silent: true })
    if (!ready || !scope() || !active || projectId.value !== id) return read
  }
  const owners = captureOwners(id)
  const changed = cold ? false : catalog.refreshPlugins(id, { silent: true })
    .then(ready => ready && catalog.enabledPlugins.some(plugin => !owners(plugin.slug)))
  const [, , newOwner] = await Promise.all([read, checkAvailability(id, owners), changed])
  if (active && newOwner && loaded.value && !error.value && !availabilityError.value) await checkAvailability(id)
  if (!loaded.value && context.value) {
    context.value = undefined
    clear()
    sort.value = 'name'
  } else await restoreDirectory()
}
const { refresh } = useProjectScopedLoader({
  projectId,
  load: ({ projectId: id }) => loadDirectory(id).finally(returning.cancel),
  onScopeExit() { active = false; inventory.reset() },
})
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      title="Plugins"
      :project-id="projectId"
      description="Browse installed plugins and check which services this project can use."
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          title="Refresh catalog"
          aria-label="Refresh catalog"
          :loading="loading || checking"
          @click="refresh"
        />
        <UiButton
          icon-left="link"
          :href="connectionsHref"
        >
          Connections
        </UiButton>
      </template>
    </ProjectPageHeader>

    <div class="flex flex-wrap items-center justify-between gap-2">
      <TabBar
        :tabs="viewOptions"
        :active-key="services ? 'providers' : 'plugins'"
        aria-label="Browse catalog by"
        @change="setView"
      />
      <UiButton
        v-if="services && (context || servicePluginSlug)"
        variant="link"
        icon-left="chevron-left"
        @click="setView('plugins')"
      >
        Back to plugins
      </UiButton>
    </div>
    <section
      class="directory"
      role="tabpanel"
      :aria-labelledby="services ? 'cs-tab-providers' : 'cs-tab-plugins'"
    >
      <header>
        <div class="flex items-center flex-wrap gap-2.5">
          <h2 class="t-h2">
            {{ services ? 'Services' : 'Installed plugins' }}
          </h2>
          <span
            role="status"
            class="text-sm text-fg-muted tabular-nums"
          >
            <template v-if="loaded && !awaitingAvailability">
              {{ count }} / {{ total }} {{ services ? total === 1 ? 'service' : 'services' : total === 1 ? 'plugin' : 'plugins' }}
            </template>
            <template v-if="loaded && loading"> Refreshing catalog…</template>
            <template v-else-if="loaded && checking"> Checking availability…</template>
          </span>
        </div>
        <div
          v-if="loaded && pluginItems.length"
          ref="filters"
          class="filters"
          role="search"
          aria-label="Plugin catalog filters"
        >
          <UiInput
            v-model="search"
            type="search"
            placeholder="Search plugins or services"
            aria-label="Search plugins or services"
            clearable
          >
            <template #prefix>
              <UiIcon
                name="search"
                class="size-4"
              />
            </template>
          </UiInput>
          <UiSelect
            v-if="services"
            aria-label="Filter by plugin"
            :model-value="servicePluginSlug"
            :options="scopeOptions"
            @update:model-value="servicePluginSlug = String($event ?? '')"
          />
          <UiSelect
            aria-label="Sort catalog"
            :model-value="sort"
            :options="sortOptions"
            @update:model-value="sort = $event === 'actions' ? 'actions' : 'name'"
          />
          <label class="flex items-center gap-2 text-sm whitespace-nowrap cursor-pointer">
            <UiSwitch
              v-model="only"
              :aria-label="onlyLabel"
            /> {{ onlyLabel }}
          </label>
          <UiButton
            v-if="services"
            size="sm"
            :disabled="!filtered"
            aria-label="Clear filters"
            @click="clearFilters"
          >
            Clear
          </UiButton>
        </div>
      </header>
      <UiCallout
        v-if="error"
        :tone="loaded ? 'warning' : 'danger'"
        class="problem"
      >
        {{ error }} <span v-if="loaded && catalogReadAt">Showing the catalog from {{ catalogReadAt.toLocaleString() }}.</span>
        <UiButton
          size="sm"
          :loading="loading"
          @click="refresh"
        >
          Retry
        </UiButton>
      </UiCallout>
      <UiCallout
        v-if="loaded && availabilityError"
        tone="warning"
        class="problem"
      >
        Service availability could not be checked.
        <span v-if="readAt">Showing results from {{ readAt.toLocaleString() }}.</span>
        <UiButton
          size="sm"
          :loading="checking"
          @click="checkAvailability(projectId)"
        >
          Retry availability
        </UiButton>
      </UiCallout>
      <UiLoadingState
        v-if="loading && !loaded"
        aria-label="Loading plugins"
        aria-busy="true"
        label="Loading plugins"
        size="lg"
      />
      <CatalogTable
        v-else-if="loaded && count"
        ref="table"
        :services="services"
        :project-id="projectId"
        :plugins="services ? pluginItems : visiblePlugins"
        :providers="services ? visibleProviders : providerItems"
        :connections-href="connectionsHref"
        :checking="checking"
        :availability-error="availabilityError"
        :read-at="readAt"
        @open="open"
        @show-services="showServices"
        @retry="checkAvailability(projectId)"
      />
      <UiLoadingState
        v-else-if="awaitingAvailability && checking"
        label="Checking availability"
      />
      <UiEmptyState
        v-else-if="loaded && !awaitingAvailability"
        :title="filtered ? 'No matching catalog items' : services ? 'No services available' : 'No plugins installed'"
        :description="filtered ? 'Clear your filters or try another plugin, service or action.' : 'Refresh the local catalog to check again.'"
        :icon="filtered ? 'search' : 'puzzle'"
      >
        <template #actions>
          <UiButton
            v-if="filtered"
            @click="clearFilters"
          >
            Clear filters
          </UiButton>
          <UiButton
            v-else
            :loading="loading"
            @click="refresh"
          >
            Refresh
          </UiButton>
        </template>
      </UiEmptyState>
    </section>
  </UiPageShell>
</template>

<style scoped>
.directory { container-type: inline-size; border-radius: var(--radius); overflow: hidden; background: var(--panel); }
.directory > header, .filters { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; }
.directory > header { padding: var(--inset); }
.filters { gap: 10px; max-width: 100%; }
.filters > :first-child { width: 254px; }
.filters :deep(.ui-select) { width: 155px; min-width: 0; }
.problem { margin: 0 var(--inset) 12px; overflow-wrap: anywhere; }
@container (max-width: 1100px) {
  .filters { width: 100%; }
  .filters > :first-child { flex: 1; min-width: 0; }
}
@container (max-width: 845px) {
  .filters { gap: 8px; }
  .filters > :first-child { flex: 1 0 100%; }
  .filters :deep(.ui-select) { flex: 1; }
}
@container (max-width: 610px) {
  .filters { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filters > :first-child { width: 100%; grid-column: 1 / -1; }
  .filters :deep(.ui-select) { width: 100%; }
  .filters > button { justify-self: end; }
}
@container (max-width: 324px) {
  .filters { grid-template-columns: minmax(0, 1fr); }
  .filters > button { justify-self: stretch; }
}
</style>
