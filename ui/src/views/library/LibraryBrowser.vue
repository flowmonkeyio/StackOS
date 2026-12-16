<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { UiButton, UiCallout, UiDialog, UiEmptyState, UiIcon, UiInput, UiLoadingState, UiSelect } from '@/components/ui'
import { toLibrarySource, type LibrarySource } from '@/lib/librarySources'
import { formatDateTime } from '@/lib/stackos/json'
import { useStackOsResourcesStore } from '@/stores/stackosResources'
import { useProjectDataStore } from '@/stores/projectData'
import LibraryReaderPanel from './LibraryReader.vue'
import { filterSources, formatSize, humanLabel, libraryLocation, pageStatus, sourceType, sourceUpdated, type LibraryQuery, type LibraryReader } from './viewModel'

const props = defineProps<{ projectId: number; query: LibraryQuery; domain?: boolean }>()
const emit = defineEmits<{ update: [patch: Partial<LibraryQuery>] }>()
const resources = useStackOsResourcesStore()
const data = useProjectDataStore()
// The route remounts only when project, domain or source family changes.
const { projectId } = props
const files = props.query.tab === 'files'
const title = files ? 'Files' : 'Saved information'
const filters = props.domain ? { pluginSlug: props.query.plugin } : {}
const search = ref('')
const statusOpen = ref(false)
const viewport = ref<HTMLElement>()
const panel = ref<InstanceType<typeof LibraryReaderPanel>>()
let active = true
onBeforeUnmount(() => {
  active = false
  if (filters.pluginSlug) resources.releaseDomain(projectId, filters.pluginSlug, files ? 'files' : 'saved')
})
const current = () => active
const schemas = computed(() => !files && resources.currentProjectId === projectId
  ? resources.resources.filter(row => !props.domain || row.plugin_slug === props.query.plugin) : [])
const sources = computed<LibrarySource[]>(() => {
  const available = resources.currentProjectId === projectId
  const rows: LibrarySource[] = !available ? [] : files
    ? resources.artifacts.map(row => toLibrarySource('artifact', row))
    : resources.records.map(row => toLibrarySource('resource_record', row))
  if (!props.domain && !files && data.currentProjectId === projectId) {
    rows.push(...data.decisions.map(row => toLibrarySource('decision', row)),
      ...data.learnings.map(row => toLibrarySource('learning', row)),
      ...data.experiments.map(row => toLibrarySource('experiment', row)))
  }
  return rows.filter(row => row.project_id === projectId && (!props.domain || row.plugin_slug === props.query.plugin))
})
const visible = computed(() => filterSources(sources.value, { ...props.query, search: search.value })
  .sort((a, b) => (sourceUpdated(b) ?? '').localeCompare(sourceUpdated(a) ?? '') || a.identity.localeCompare(b.identity)))
const selected = computed(() => visible.value.find(row => row.identity === props.query.item))
const schema = (row: LibrarySource) => row.source_kind === 'resource_record'
  ? schemas.value.find(s => s.id === row.payload.resource_id && s.key === row.resource_key && s.plugin_slug === row.plugin_slug) : undefined
function typeLabel(row: LibrarySource) { return humanLabel(schema(row)?.name ?? sourceType(row)) }
const plugins = computed(() => [
  { value: '', label: 'All plugins' },
  ...[...new Set([...schemas.value.map(row => row.plugin_slug), ...sources.value.map(row => row.plugin_slug), props.query.plugin]
    .filter((value): value is string => Boolean(value)))].sort().map(value => ({ value, label: humanLabel(value) })),
])
const types = computed(() => {
  const values = new Map<string, string>()
  if (!files && !props.query.plugin) {
    for (const key of ['decision', 'learning', 'experiment']) values.set(key, humanLabel(key))
  }
  for (const item of schemas.value) if (!props.query.plugin || item.plugin_slug === props.query.plugin) values.set(item.key, humanLabel(item.name))
  for (const row of sources.value) if (!props.query.plugin || row.plugin_slug === props.query.plugin) values.set(sourceType(row), typeLabel(row))
  if (props.query.type && !values.has(props.query.type)) values.set(props.query.type, humanLabel(props.query.type))
  return [{ value: '', label: files ? 'All kinds' : 'All types' }, ...[...values].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label))]
})
const filtered = computed(() => !!(search.value || props.query.type || (!props.domain && props.query.plugin)))
function checkSelection() {
  if (props.query.item && !selected.value) emit('update', { item: '' })
}
function setSearch(value: string | number | null) {
  search.value = String(value ?? '')
  checkSelection()
}
function clear() {
  search.value = ''
  emit('update', { type: '', plugin: props.domain ? props.query.plugin : '' })
}
const readers = computed<LibraryReader[]>(() => {
  const result: LibraryReader[] = files ? [{
    kind: 'artifact', label: 'Files', page: resources.artifactPage, count: resources.artifacts.length,
    refresh: () => resources.refreshArtifacts(projectId, filters, false, current), more: resources.loadMoreArtifacts,
  }] : [{
    kind: 'resource_record', label: props.domain ? title : 'Saved records', page: resources.recordPage, count: resources.records.length,
    refresh: () => resources.refreshRecords(projectId, filters, current), more: resources.loadMoreRecords,
  }]
  if (!files && !props.domain) {
    for (const [key, kind] of [['decisions', 'decision'], ['learnings', 'learning'], ['experiments', 'experiment']] as const) {
      result.push({
        kind, label: humanLabel(key), page: data.pages[key], count: data[key].length,
        refresh: () => data.refreshSource(projectId, key, current), more: () => data.loadMore(key),
      })
    }
  }
  return result
})
const reader = computed(() => readers.value.find(r => props.query.item.startsWith(r.kind + ':')))
const loading = computed(() => (!files && resources.schemaLoading) || readers.value.some(r => r.page.loading))
const cold = computed(() => !visible.value.length && readers.value.some(r => r.page.loading && !r.page.loaded))
const errors = computed(() => readers.value.filter(r => r.page.error))
const more = computed(() => readers.value.filter(r => r.page.next_cursor !== null && !r.page.error))
const emptyMessage = computed(() => errors.value.length ? 'Source unavailable' : filtered.value ? 'No matches'
  : props.domain ? `No ${title.toLowerCase()} saved for this domain.` : files ? 'No saved files yet' : 'No saved information yet')

function descriptions() { return resources.refreshSchemas(projectId, filters) }
async function read(source: LibraryReader, first: boolean, initial = false) {
  await (first ? source.refresh() : source.more())
  if (!active || source.kind !== reader.value?.kind) return
  if (source.page.denied || (!initial && first && !source.page.error && !selected.value)) emit('update', { item: '' })
}
function refresh(initial = false) {
  return Promise.all([
    ...(!files ? [descriptions()] : []),
    ...readers.value.map(source => read(source, true, initial)),
  ])
}
function retry(source: LibraryReader) { return read(source, !source.page.failedNext) }
function loadMore() { return Promise.all(more.value.map(r => read(r, false))) }
function date(row: LibrarySource) {
  const stamp = sourceUpdated(row)
  return stamp ? new Date(stamp).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : '—'
}
function icon(row: LibrarySource) {
  return row.source_kind === 'artifact' && row.plugin_slug === 'finance' ? 'lock' :
    { artifact: 'file', resource_record: 'file-text', decision: 'tasks', learning: 'light-bulb', experiment: 'beaker' }[row.source_kind]
}
function inspect(item: string) { emit('update', { item }) }
function rowClick(row: LibrarySource, event: MouseEvent) {
  const button = (event.currentTarget as HTMLElement).querySelector<HTMLButtonElement>('button')
  button?.focus({ preventScroll: true })
  inspect(row.identity)
}

defineExpose({ refresh, loading, checkSelection, viewport, stepBack: () => panel.value?.stepBack() })
void refresh(true)
</script>

<template>
  <section
    class="library-list"
    :aria-label="title"
  >
    <header class="list-head">
      <div class="flex items-center flex-wrap gap-2.5">
        <h2 class="t-h2">
          {{ title }}
        </h2>
        <span
          class="text-sm text-fg-muted tabular-nums"
          role="status"
        >
          <template v-if="!cold && readers.some(r => r.page.loaded)">{{ visible.length }} {{ filtered ? 'matches' : 'loaded' }}</template>
          <template v-if="!cold && loading"> Refreshing…</template>
        </span>
      </div>
      <RouterLink
        v-if="domain"
        class="focus-ring inline-flex items-center gap-1 rounded-sm font-medium"
        :to="libraryLocation(projectId, { tab: query.tab, plugin: query.plugin, type: query.type })"
      >
        Open in Library<span class="sr-only"> {{ title }}</span><UiIcon
          name="arrow-up-right"
          class="size-4"
        />
      </RouterLink>
      <div class="library-filters">
        <UiInput
          :model-value="search"
          type="search"
          :placeholder="files ? 'Search files' : 'Search saved information'"
          :aria-label="files ? 'Search files' : 'Search saved information'"
          clearable
          @update:model-value="setSearch"
        >
          <template #prefix>
            <UiIcon
              name="search"
              class="size-4"
            />
          </template>
        </UiInput>
        <UiSelect
          v-if="!domain"
          :model-value="query.plugin"
          :options="plugins"
          aria-label="Plugin"
          @update:model-value="emit('update', { plugin: String($event ?? ''), type: '' })"
        />
        <UiSelect
          :model-value="query.type"
          :options="types"
          aria-label="Type"
          @update:model-value="emit('update', { type: String($event ?? '') })"
        />
        <UiButton
          aria-label="Clear filters"
          :disabled="!filtered"
          @click="clear"
        >
          Clear
        </UiButton>
      </div>
    </header>
    <UiCallout
      v-if="!files && resources.schemaError"
      tone="warning"
      class="source-warning"
    >
      {{ resources.schemaLoaded ? 'Field descriptions could not be refreshed. Showing last accepted labels and fields.' : 'Field descriptions unavailable. Saved sources remain readable in Source data.' }}
      <UiButton
        size="sm"
        @click="descriptions"
      >
        Retry field descriptions
      </UiButton>
    </UiCallout>
    <UiCallout
      v-for="r in errors"
      :key="r.kind"
      tone="warning"
      class="source-warning"
    >
      <strong>{{ r.label }} · {{ pageStatus(r.page) }}</strong>
      <span v-if="r.page.readAt"> · {{ r.page.readAt.toLocaleString() }}</span>
      <p>{{ r.page.error }}</p>
      <UiButton
        size="sm"
        :loading="r.page.loading"
        @click="retry(r)"
      >
        Retry {{ r.label }}
      </UiButton>
    </UiCallout>
    <UiLoadingState
      v-if="cold"
      size="lg"
      :label="'Loading ' + title.toLowerCase()"
    />
    <div
      v-else-if="visible.length"
      ref="viewport"
      data-library-list
      class="list-viewport focus-ring-inset"
      role="region"
      tabindex="0"
      :aria-label="title"
    >
      <table :aria-label="title">
        <thead>
          <tr>
            <th scope="col">
              Name
            </th>
            <th scope="col">
              {{ files ? 'Kind' : 'Type' }}
            </th>
            <th
              v-if="!domain"
              scope="col"
            >
              Plugin
            </th>
            <th
              v-if="files"
              scope="col"
            >
              Size
            </th>
            <th scope="col">
              {{ files ? 'Added' : 'Updated' }}
            </th>
            <th scope="col">
              <span class="sr-only">Inspect</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in visible"
            :key="row.identity"
            :class="{ selected: row.identity === query.item }"
            @click="rowClick(row, $event)"
          >
            <td class="name">
              <button
                type="button"
                class="source-name focus-ring-inset"
                :data-source="row.identity"
                :title="row.title"
                :aria-description="typeLabel(row) + ' · ' + row.identity"
                @click.stop="inspect(row.identity)"
                @keydown.enter.prevent.stop="inspect(row.identity)"
                @keydown.space.prevent.stop="inspect(row.identity)"
              >
                <span
                  class="source-icon"
                  :class="row.source_kind"
                ><UiIcon
                  :name="icon(row)"
                  class="size-[19px]"
                /></span>
                <span class="min-w-0">
                  <strong>{{ row.title }}</strong>
                  <small v-if="row.source_kind === 'artifact'">{{ [row.payload.mime_type, row.payload.status].filter(Boolean).join(' · ') }}</small>
                </span>
              </button>
            </td>
            <td>{{ typeLabel(row) }}</td>
            <td v-if="!domain">
              {{ row.plugin_slug ? humanLabel(row.plugin_slug) : 'Project' }}
            </td>
            <td
              v-if="row.source_kind === 'artifact'"
              class="tabular-nums"
            >
              {{ formatSize(row.payload.size_bytes) }}
            </td>
            <td
              class="text-fg-muted tabular-nums"
              :title="sourceUpdated(row) ? formatDateTime(sourceUpdated(row)!) : undefined"
            >
              {{ date(row) }}
            </td>
            <td class="chevron">
              <UiIcon
                name="chevron-right"
                class="size-4"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <UiEmptyState
      v-else
      :title="emptyMessage"
      :icon="filtered ? 'search' : files ? 'folder' : 'book'"
      :description="errors.length ? 'Retry the unavailable source.' : filtered ? 'Change your search or remove a filter.' : 'Project items appear here when an agent saves them.'"
    />
    <footer
      v-if="!cold && (!domain || more.length || filtered || errors.length)"
      class="list-head border-t border-subtle text-sm text-fg-muted"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span role="status">{{ errors.length ? 'Some sources are unavailable.' : more.length ? 'More available. Search covers loaded items.' : loading ? 'Refreshing sources…' : 'All pages loaded.' }}</span>
        <UiButton
          v-if="!domain"
          variant="link"
          @click="statusOpen = true"
        >
          Source status
        </UiButton>
      </div>
      <UiButton
        v-if="more.length"
        size="sm"
        icon-right="chevron-down"
        :loading="more.some(r => r.page.loading)"
        @click="loadMore"
      >
        Load more {{ more.length === 1 ? more[0]!.label : 'items' }}
      </UiButton>
    </footer>
  </section>
  <UiDialog
    v-model="statusOpen"
    title="Source status"
    :description="title"
  >
    <p class="mb-4 text-fg-muted">
      Search and filters apply to loaded items. You can read the next page for each source independently.
    </p>
    <div
      v-for="r in readers"
      :key="r.kind"
      class="flex flex-wrap items-center justify-between gap-3 py-3 border-t border-subtle"
    >
      <div>
        <h3 class="font-medium">
          {{ r.label }}
        </h3>
        <p
          class="text-sm text-fg-muted"
          role="status"
        >
          <template v-if="r.page.loaded">
            {{ r.count }} loaded ·
          </template>{{ pageStatus(r.page) }}
        </p>
        <p
          v-if="r.page.error"
          class="text-sm text-danger-fg"
        >
          {{ r.page.error }}
        </p>
      </div>
      <UiButton
        v-if="r.page.error"
        size="sm"
        :loading="r.page.loading"
        @click="retry(r)"
      >
        Retry {{ r.label }}
      </UiButton>
      <UiButton
        v-else-if="r.page.next_cursor !== null"
        size="sm"
        :loading="r.page.loading"
        @click="read(r, false)"
      >
        Load more {{ r.label }}
      </UiButton>
    </div>
    <template #footer>
      <UiButton
        variant="primary"
        @click="statusOpen = false"
      >
        View {{ visible.length }} {{ visible.length === 1 ? 'result' : 'results' }}
      </UiButton>
    </template>
  </UiDialog>
  <LibraryReaderPanel
    v-if="query.item"
    ref="panel"
    :route-dialog="!domain"
    :rows="visible"
    :identity="query.item"
    :schema="selected && schema(selected)"
    :schema-error="resources.schemaError"
    :schema-loaded="resources.schemaLoaded"
    :reader="reader"
    :type-label="selected ? typeLabel(selected) : ''"
    @retry="reader && retry(reader)"
    @schema="descriptions"
    @inspect="inspect"
  />
</template>

<style scoped>
.library-list { min-width: 0; overflow: hidden; background: var(--panel); border-radius: var(--radius); container-type: inline-size; }
.list-head, .library-filters { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.list-head { padding: var(--inset); }
.library-filters { gap: 10px; max-width: 100%; }
.library-filters > :first-child { width: 256px; }
.library-filters :deep(.ui-select) { width: 176px; min-width: 0; }
.source-warning { margin: 0 var(--inset) 12px; overflow-wrap: anywhere; }
.list-viewport { max-height: clamp(294px, calc(100dvh - 454px), 750px); overflow: auto; overscroll-behavior: contain; scroll-padding-block-start: 42px; }
table { width: 100%; text-align: left; border-collapse: collapse; }
td, th { padding: 13px 18px; border-bottom: 1px solid var(--line); vertical-align: middle; overflow-wrap: anywhere; }
th { position: sticky; top: 0; z-index: 1; background: var(--soft); color: var(--muted); font-size: 12px; font-weight: 550; padding-block: 10px; }
td { font-size: 13px; }
td.name { width: 44%; padding-block: 9px; }
.source-name { display: flex; align-items: center; gap: 12px; min-height: 39px; width: 100%; line-height: 1.38; text-align: left; }
.source-name strong { font-weight: 560; font-size: 14px; }
.source-name small { display: block; color: var(--muted); margin-top: 3px; }
.source-icon { flex: none; display: grid; place-items: center; width: 35px; height: 35px; border-radius: 11px; color: var(--teal); background: var(--soft); }
.source-icon.decision { color: var(--amber); background: var(--amber-bg); }
.source-icon.experiment { color: var(--blue); background: var(--blue-bg); }
.source-icon.learning { color: var(--green); background: var(--green-bg); }
td.chevron { width: 42px; color: var(--muted); }
tbody tr { cursor: pointer; }
tbody tr:last-child td { border: 0; }
tbody tr:hover { background: var(--soft); }
tr.selected { background: var(--accent-bg); }
@container (max-width: 1100px) {
  .library-filters { width: 100%; }
  .library-filters > :first-child { flex: 1; min-width: 0; }
}
@container (max-width: 855px) {
  td, th { padding-inline: 12px; }
  td.name { width: 38%; }
  .library-filters { gap: 8px; }
  .library-filters > :first-child { flex: 1 0 100%; }
  .library-filters :deep(.ui-select) { flex: 1; }
}
@container (max-width: 715px) {
  thead { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
  table, tbody { display: block; }
  tbody tr { display: flex; flex-wrap: wrap; align-items: baseline; position: relative; gap: 3px 10px; padding: 14px 17px 14px 61px; border-top: 1px solid var(--line); }
  td, td.name { border: 0; padding: 0; font-size: 12px; color: var(--muted); }
  td.name { position: static; width: 100%; padding-right: 16px; color: var(--text); }
  .source-name { min-height: 28px; }
  .source-icon { position: absolute; left: 15px; top: 14px; }
  td.chevron { position: absolute; width: auto; right: 13px; top: 15px; }
  .list-viewport { max-height: min(64dvh, 680px); }
}
@container (max-width: 610px) {
  .library-filters { display: grid; grid-template-columns: minmax(0, 1fr) 52px; }
  .library-filters:has(> .ui-select + .ui-select) { grid-template-columns: repeat(2, minmax(0, 1fr)) 52px; }
  .library-filters > :first-child { width: 100%; grid-column: 1 / -1; }
  .library-filters :deep(.ui-select) { width: 100%; }
  .library-filters > button { padding-inline: 4px; font-size: 12px; }
}
@container (max-width: 324px) {
  .library-filters, .library-filters:has(> .ui-select + .ui-select) { grid-template-columns: minmax(0, 1fr); }
}
</style>
