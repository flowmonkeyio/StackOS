<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { UiButton, UiCallout, UiEmptyState, UiIcon, UiInput } from '@/components/ui'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { SchemaNotePage as NotePage } from '@/api'
import { groupNotes, noteLabel, notePreview } from './viewModel'

const props = defineProps<{ projectId: number; selected?: string; disabled: boolean }>()
const emit = defineEmits<{ select: [id: string]; denied: [] }>()
const query = ref('')
const filtered = computed(() => !!query.value.trim())
const trash = ref(false)
const page = ref<NotePage>()
const groups = computed(() => {
  const items = (page.value?.items ?? []).map(item => ({ ...item, snippet: notePreview(item) }))
  // Preserve the server's ranking across folders for search results.
  return filtered.value && items.length ? [['', items] as const] : groupNotes(items)
})
const loading = ref(false)
const error = ref('')
const form = ref<HTMLFormElement>()
let controller: AbortController | undefined
let delay: ReturnType<typeof setTimeout> | undefined

function retire() {
  cancel()
  loading.value = false
  page.value = undefined
  error.value = 'Could not load project notes.'
}

function cancel() {
  clearTimeout(delay)
  controller?.abort()
}

async function load(more = false) {
  cancel()
  const { signal } = controller = new AbortController()
  loading.value = true
  error.value = ''
  const previous = page.value?.items ?? []
  const items = more ? [...previous] : []
  // Refresh as much as the reader has already opened. Otherwise refreshing
  // after a save drops the selected row whenever it was on a later page.
  const wanted = more ? items.length + 50 : Math.max(previous.length, 50)
  try {
    while (items.length < wanted) {
      const result = await callOperation<NotePage>('note.search', {
        project_id: props.projectId, query: query.value.trim(), trash: trash.value,
        limit: Math.min(100, wanted - items.length), offset: items.length,
      }, { signal })
      if (signal.aborted) return
      items.push(...result.items)
      if (!result.items.length || items.length >= result.total || items.length >= wanted) {
        page.value = { ...result, items }
        break
      }
    }
  } catch (err) {
    if (signal.aborted) return
    if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
      page.value = undefined
      emit('denied')
    }
    error.value = 'Could not load project notes.'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}

function filter(text: string, trashed: boolean, immediate = true) {
  cancel()
  query.value = text
  trash.value = trashed
  page.value = undefined
  loading.value = true
  error.value = ''
  if (immediate) void load()
  else delay = setTimeout(load, 200)
}

function focus() {
  const input = form.value?.querySelector('input')
  input?.focus()
  return input === document.activeElement
}

function clearSearch() {
  filter('', trash.value)
  focus()
}

onMounted(() => load())
onBeforeUnmount(cancel)
defineExpose({ loading, load, filter, retire, focus })
</script>

<template>
  <nav
    aria-label="Project notes"
    class="notes-list"
  >
    <div class="notes-tools">
      <h2 class="t-h2">
        {{ trash ? 'Trash' : 'Notes' }}
        <span
          role="status"
          class="ml-1 text-sm font-normal tabular-nums text-fg-muted"
        >{{ page && !error && !loading ? page.total.toLocaleString() : '' }}</span>
      </h2>
      <form
        ref="form"
        class="min-w-0"
        role="search"
        @submit.prevent="load()"
      >
        <UiInput
          :model-value="query"
          type="search"
          maxlength="513"
          :placeholder="trash ? 'Search trash' : 'Search notes or #tag'"
          :aria-label="trash ? 'Search trash' : 'Search notes'"
          @update:model-value="filter(String($event ?? ''), trash, false)"
        >
          <template #prefix>
            <UiIcon
              name="search"
              class="size-4"
            />
          </template>
        </UiInput>
      </form>
      <UiButton
        :icon-left="trash ? 'chevron-left' : 'trash'"
        :variant="trash ? 'secondary' : 'ghost'"
        @click="filter('', !trash)"
      >
        {{ trash ? 'Back to notes' : 'Trash' }}
      </UiButton>
    </div>
    <p
      v-if="loading"
      class="text-sm text-fg-muted"
      role="status"
    >
      Searching…
    </p>
    <UiCallout
      v-else-if="error"
      tone="warning"
    >
      {{ error }}
      <UiButton
        size="sm"
        variant="link"
        @click="load()"
      >
        Retry
      </UiButton>
    </UiCallout>
    <UiEmptyState
      v-else-if="page && !page.total"
      role="status"
      :icon="filtered ? 'search' : trash ? 'trash' : 'book'"
      :title="filtered ? 'No matching notes' : trash ? 'Trash is empty' : 'No notes yet'"
      :description="filtered
        ? 'Try another search or clear it to see all ' + (trash ? 'trashed notes.' : 'notes.')
        : trash ? 'Notes you move to Trash will appear here.' : 'Choose New note to write your first project note.'"
    >
      <template
        v-if="filtered"
        #actions
      >
        <UiButton @click="clearSearch">
          Clear search
        </UiButton>
      </template>
    </UiEmptyState>
    <div
      v-if="groups.length"
      class="list-scroll"
    >
      <component
        :is="folder ? 'details' : 'div'"
        v-for="[folder, entries] of groups"
        :key="folder"
        :open="folder ? true : undefined"
      >
        <summary
          v-if="folder"
          class="py-2 text-xs font-medium text-fg-muted cursor-pointer"
        >
          <UiIcon
            name="folder"
            class="inline size-4 mr-1"
          />{{ folder }}
        </summary>
        <button
          v-for="entry in entries"
          :key="entry.note_id"
          class="note-item"
          type="button"
          :disabled="disabled"
          :aria-current="selected === entry.note_id ? 'true' : undefined"
          :title="entry.path"
          @click="emit('select', entry.note_id)"
        >
          <span class="min-w-0">
            <span class="sr-only">Open {{ entry.path }} </span>
            <span class="block font-medium">{{ noteLabel(entry.title) }}</span>
            <span
              v-if="filtered && entry.path.includes('/')"
              class="block text-xs text-fg-muted"
            >{{ entry.path }}</span>
            <span
              v-if="entry.snippet"
              class="mt-1 text-xs text-fg-muted line-clamp-2"
            >{{ entry.snippet }}</span>
          </span>
        </button>
      </component>
      <UiButton
        v-if="page && page.items.length < page.total"
        size="sm"
        block
        :loading="loading"
        @click="load(true)"
      >
        Load more
      </UiButton>
    </div>
  </nav>
</template>

<style scoped>
.notes-list {
  container: note-list / inline-size;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: var(--inset);
  overflow-wrap: anywhere;
}
.notes-tools {
  display: grid;
  grid-template-columns: 1fr minmax(0, 235px) auto;
  align-items: center;
  gap: 10px;
}
.notes-tools h2 { font-size: 19px; font-weight: 550; }
@container note-list (max-width: 480px) {
  .notes-tools { grid-template-columns: minmax(0, 1fr) auto; }
  .notes-tools form { grid-column: 1 / -1; grid-row: 2; }
}
.list-scroll { max-height: max(270px, 58vh); overflow-y: auto; }
.note-item {
  display: flex;
  align-items: flex-start;
  width: 100%;
  padding: 10px;
  gap: 8px;
  border-radius: 10px;
  font-size: 14px;
  text-align: left;
  cursor: pointer;
}
.note-item:hover { background: var(--hover); }
.note-item:hover .font-medium { text-decoration: underline; text-underline-offset: 3px; }
.note-item[aria-current] { background: var(--soft); box-shadow: inset 0 0 0 1px var(--line-strong); }
.note-item:focus-visible { outline: 2px solid var(--focus); outline-offset: -2px; }
</style>
