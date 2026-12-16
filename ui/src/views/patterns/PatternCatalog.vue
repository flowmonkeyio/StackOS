<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { PatternListInputSource, type SchemaPatternSummary } from '@/api'
import {
  UiBadge, UiButton, UiCallout, UiEmptyState, UiIcon, UiIconButton, UiInput,
  UiLoadingState, UiPageHeader, UiSelect,
} from '@/components/ui'
import { patternPageSize, type usePatterns } from '@/composables/usePatterns'
import { formatAbsoluteDateTime, formatShortDate } from '@/lib/stackos/time'

const props = defineProps<{ patterns: ReturnType<typeof usePatterns>; canAdd: boolean }>()
const emit = defineEmits<{ add: []; tags: [row?: SchemaPatternSummary]; tag: [tag: string] }>()
const { page, pageChecked, loading, error, query, source, tags, previous } = props.patterns
const panel = ref<HTMLElement>()
const filtered = computed(() => Boolean(query.value || tags.value.length || source.value !== 'all'))
const offset = computed(() => previous.value.length * patternPageSize)
const sourceOptions = [
  { value: PatternListInputSource.all, label: 'All sources' },
  { value: PatternListInputSource.stackos, label: 'StackOS' },
  { value: PatternListInputSource.customized, label: 'Customized' },
  { value: PatternListInputSource.custom, label: 'Custom' },
]

function focus(id?: number) {
  const target = id && panel.value?.querySelector<HTMLElement>(`a[data-pattern="${id}"]`)
  if (target) target.focus({ preventScroll: true })
  else panel.value?.querySelector('input')?.focus({ preventScroll: true })
}
defineExpose({ focus })

function clear() {
  void props.patterns.filter({ query: '', source: PatternListInputSource.all, tags: [] })
  focus()
}

async function turn(direction: 'back' | 'next') {
  void props.patterns[direction]()
  await nextTick()
  panel.value?.focus({ preventScroll: true })
  panel.value?.scrollIntoView?.({ block: 'start' })
}
</script>

<template>
  <UiPageHeader
    title="Patterns"
    description="Reusable guidance for every project on this device."
  >
    <template #actions>
      <UiIconButton
        aria-label="Refresh patterns"
        title="Refresh patterns"
        :loading="loading"
        @click="patterns.load"
      >
        <UiIcon
          name="refresh"
          class="size-5"
        />
      </UiIconButton>
      <UiButton
        variant="primary"
        icon-left="plus"
        :disabled="!canAdd"
        @click="emit('add')"
      >
        Add pattern
      </UiButton>
    </template>
  </UiPageHeader>
  <section
    ref="panel"
    class="browser"
    tabindex="-1"
    aria-label="Patterns"
  >
    <div class="toolbar">
      <div class="search">
        <UiInput
          :model-value="query"
          type="search"
          placeholder="Find a pattern"
          aria-label="Find a pattern"
          :maxlength="1000"
          @update:model-value="patterns.filter({ query: String($event ?? '') })"
        >
          <template #prefix>
            <UiIcon
              name="search"
              class="size-4"
            />
          </template>
        </UiInput>
      </div>
      <div class="source">
        <UiSelect
          :model-value="source"
          :options="sourceOptions"
          aria-label="Pattern source"
          @update:model-value="patterns.filter({ source: sourceOptions.find(option => option.value === $event)?.value ?? PatternListInputSource.all })"
        />
      </div>
      <UiButton
        icon-left="filter"
        :disabled="!page || loading"
        @click="emit('tags')"
      >
        Tags <span v-if="tags.length">{{ tags.length }}</span>
      </UiButton>
    </div>
    <div
      v-if="filtered"
      class="filters flex flex-wrap items-center gap-2"
      role="group"
      aria-label="Active filters"
    >
      <span
        v-if="tags.length > 1"
        class="text-xs text-fg-muted"
      >Any of</span>
      <button
        v-for="tag in tags.slice(0,4)"
        :key="tag"
        class="focus-ring tag chosen"
        type="button"
        :aria-label="`Remove tag ${tag}`"
        @click="emit('tag', tag)"
      >
        <span class="truncate">{{ tag }}</span><UiIcon
          name="close"
          class="size-3.5"
        />
      </button>
      <UiButton
        v-if="tags.length > 4"
        size="sm"
        @click="emit('tags')"
      >
        +{{ tags.length - 4 }} more
      </UiButton>
      <UiButton
        size="sm"
        variant="ghost"
        @click="clear"
      >
        Clear filters
      </UiButton>
    </div>
    <UiLoadingState
      v-if="loading && !page"
      label="Loading patterns…"
    />
    <UiCallout
      v-if="error"
      class="error"
      role="alert"
      :tone="page ? 'warning' : 'danger'"
      :title="page ? 'Could not refresh patterns' : 'Could not load patterns'"
    >
      {{ error }} <span v-if="page">Last checked {{ pageChecked }}.</span>
      <template #actions>
        <UiButton
          size="sm"
          @click="patterns.load"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <template v-if="page">
      <span
        v-if="loading"
        class="sr-only"
        role="status"
      >Refreshing patterns…</span>
      <UiEmptyState
        v-if="page.catalog_total === 0 && !error"
        title="No patterns yet"
        description="Add reusable guidance to share across your projects."
      />
      <UiEmptyState
        v-else-if="!page.items.length && !error"
        :title="previous.length ? 'No more patterns' : 'No matching patterns'"
        :description="previous.length ? 'Return to the previous page.' : 'Try another search or clear the filters.'"
      />
      <template v-if="page.items.length">
        <div
          class="pattern-row labels"
          aria-hidden="true"
        >
          <span>Pattern</span><span>Source</span><span>Tags</span><span class="text-right">Updated</span>
        </div>
        <article
          v-for="row in page.items"
          :key="row.id"
          class="pattern-row entry"
        >
          <div class="record">
            <RouterLink
              :to="`/patterns/${row.id}`"
              :data-pattern="row.id"
              class="focus-ring entry-title"
            >{{ row.title }}</RouterLink>
            <p
              v-if="row.summary"
              class="summary text-fg-muted"
              :title="row.summary"
            >
              {{ row.summary }}
            </p>
          </div>
          <div>
            <UiBadge :tone="row.source === 'custom' ? 'info' : row.source === 'customized' ? 'accent' : 'neutral'">
              {{ row.source_label }}
            </UiBadge>
          </div>
          <div
            v-if="row.tags.length"
            class="tags"
          >
            <button
              v-for="tag in row.tags.slice(0,2)"
              :key="tag"
              type="button"
              class="tag focus-ring"
              :title="tag"
              :aria-pressed="tags.includes(tag)"
              :aria-label="`Filter by ${tag}`"
              :disabled="tags.length >= 50 && !tags.includes(tag)"
              @click="emit('tag', tag)"
            >
              <span class="truncate">{{ tag }}</span>
            </button>
            <button
              v-if="row.tags.length > 2"
              type="button"
              class="tag chosen shrink-0 focus-ring"
              :aria-label="`+${row.tags.length - 2}, view all ${row.tags.length} tags for ${row.title}`"
              @click="emit('tags', row)"
            >
              +{{ row.tags.length - 2 }}
            </button>
          </div>
          <span
            v-else
            class="tags text-fg-muted"
          >No tags</span>
          <time
            class="text-right text-fg-muted"
            :datetime="row.updated_at"
            :title="formatAbsoluteDateTime(row.updated_at)"
            :aria-label="`Updated ${formatAbsoluteDateTime(row.updated_at)}`"
          >{{ formatShortDate(row.updated_at) }}</time>
        </article>
      </template>
    </template>
    <footer
      v-if="previous.length || page?.items.length"
      class="toolbar pages"
    >
      <span
        v-if="page?.items.length"
        role="status"
      >
        {{ offset + 1 }}–{{ offset + page.items.length }} of {{ page.total_estimate }} {{ page.total_estimate === 1 ? 'pattern' : 'patterns' }}
      </span>
      <div class="flex gap-2">
        <UiButton
          size="sm"
          icon-left="chevron-left"
          :disabled="!previous.length || loading"
          @click="turn('back')"
        >
          Previous
        </UiButton>
        <UiButton
          size="sm"
          icon-right="chevron-right"
          :disabled="!page?.next_cursor || loading || !!error"
          @click="turn('next')"
        >
          Next
        </UiButton>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.browser { container-type: inline-size; background: var(--panel); border-radius: var(--radius); scroll-margin-top: var(--edge); }
.browser:focus { outline: none; }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: var(--inset); }
.search { flex: 1 1 175px; min-width: 0; max-width: 520px; margin-right: auto; }
.source { min-width: 155px; }
.filters { padding: 0 var(--inset) var(--inset); }
.error { margin: 0 var(--inset) var(--inset); }
.pattern-row { display: grid; grid-template-columns: minmax(0,1.9fr) minmax(155px,.68fr) minmax(193px,1fr) 86px; gap: var(--space); align-items: center; padding: 15px var(--inset); border-bottom: 1px solid var(--line); font-size: 13px; }
.labels { color: var(--faint); padding-block: 8px 13px; font-weight: 470; }
.record { display: grid; grid-template-columns: minmax(0,1fr); gap: 6px; align-self: stretch; padding: 3px 0; }
.entry-title { border-radius: 5px; padding: 2px 4px; margin: -2px -4px; font-size: 15px; font-weight: 570; line-height: 1.35; overflow-wrap: anywhere; }
.entry-title:hover { color: var(--accent); }
.summary { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 1; overflow: hidden; overflow-wrap: anywhere; font-weight: 430; }
.tags, .tag { display: flex; gap: 6px; align-items: center; min-width: 0; }
.tag { max-width: 100%; border-radius: 18px; font-size: 12.5px; font-weight: 470; color: var(--muted); background: var(--soft); padding: 5px 10px; }
.tag.chosen, .tag[aria-pressed=true] { background: var(--accent-bg); color: var(--accent); }
.tag:hover { background: var(--hover); color: var(--text); }
.pages { justify-content: space-between; color: var(--muted); font-size: 13px; }
@container (max-width: 785px) {
  .pattern-row { grid-template-columns: minmax(0,1fr) auto; gap: 10px 12px; }
  .labels { display: none; }
  .record { grid-column: span 2; }
  .summary { -webkit-line-clamp: 2; }
  .tags { grid-row: 3; grid-column: span 2; }
  time { grid-area: 2/2; }
  .search { max-width: 100%; }
}
@container (max-width: 520px) {
  .search { flex-basis: 100%; }
  .source { flex: 1; min-width: 134px; }
}
</style>
