<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { UiButton, UiCallout, UiIcon, UiInput } from '@/components/ui'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import type { SchemaNotePage as NotePage } from '@/api'
import { groupNotes } from './viewModel'

const props = defineProps<{ projectId: number; selected?: string; disabled: boolean }>()
const emit = defineEmits<{ select: [id: string]; denied: [] }>()
const query = ref('')
const trash = ref(false)
const page = ref<NotePage>()
const groups = computed(() => groupNotes(page.value?.items ?? []))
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
  const previous = more ? page.value?.items ?? [] : []
  try {
    const result = await callOperation<NotePage>('note.search', {
      project_id: props.projectId, query: query.value.trim(), trash: trash.value, limit: 50, offset: previous.length,
    }, { signal })
    if (!signal.aborted) page.value = { ...result, items: [...previous, ...result.items] }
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

onMounted(() => load())
onBeforeUnmount(cancel)
defineExpose({ loading, load, filter, retire, focus: () => form.value?.querySelector('input')?.focus() })
</script>

<template>
  <nav
    aria-label="Project notes"
    class="notes-list"
  >
    <form
      ref="form"
      class="flex items-center gap-1"
      role="search"
      @submit.prevent="load()"
    >
      <UiInput
        :model-value="query"
        type="search"
        maxlength="200"
        placeholder="Search notes"
        aria-label="Search notes"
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
    <div class="flex flex-wrap items-center gap-1">
      <UiButton
        size="sm"
        :variant="trash ? 'ghost' : 'secondary'"
        :aria-pressed="!trash"
        @click="filter('', false)"
      >
        Notes
      </UiButton>
      <UiButton
        size="sm"
        icon-left="trash"
        :variant="trash ? 'secondary' : 'ghost'"
        :aria-pressed="trash"
        @click="filter('', true)"
      >
        Trash
      </UiButton>
      <span
        class="ml-auto text-xs text-fg-muted tabular-nums"
        role="status"
      >
        {{ loading ? 'Searching…' : page ? page.total : '' }}
      </span>
    </div>
    <UiCallout
      v-if="error"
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
    <p
      v-else-if="page && !page.total"
      class="p-2 text-sm text-fg-muted"
    >
      {{ query ? 'No matching notes.' : trash ? 'Trash is empty.' : 'No notes yet. Choose New note to begin.' }}
    </p>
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
          :aria-label="'Open ' + entry.path"
          @click="emit('select', entry.note_id)"
        >
          <UiIcon
            name="file-text"
            class="mt-0.5 size-4 shrink-0 text-fg-muted"
          />
          <span class="min-w-0">
            <span class="block font-medium">{{ entry.title }}</span>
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
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  overflow-wrap: anywhere;
}
.list-scroll { max-height: max(270px, 58vh); overflow-y: auto; }
.note-item {
  display: flex;
  align-items: flex-start;
  width: 100%;
  padding: 10px;
  gap: 8px;
  border-radius: 10px;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.note-item:hover { background: var(--hover); }
.note-item[aria-current] { background: var(--soft); box-shadow: inset 0 0 0 1px var(--line-strong); }
.note-item:focus-visible { outline: 2px solid var(--focus); outline-offset: -2px; }
</style>
