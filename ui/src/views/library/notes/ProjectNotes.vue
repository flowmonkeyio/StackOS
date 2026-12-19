<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { UiButton, UiCallout, UiConfirmDialog, UiEmptyState, UiFormField, UiInput } from '@/components/ui'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import NoteEditor from './NoteEditor.vue'
import NoteReader from './NoteReader.vue'
import NotesList from './NotesList.vue'
import type { SchemaNoteDetail as NoteDetail, SchemaNoteLink as NoteLink, SchemaWriteEnvelopeNoteSummary } from '@/api'
import { markdownPath } from './viewModel'
import { useDraftGuard } from './useDraftGuard'

// Library remounts this entire workspace when the project changes.
const { projectId } = defineProps<{ projectId: number }>()
const list = ref<InstanceType<typeof NotesList>>()
const note = ref<NoteDetail>()
const title = ref<HTMLElement>()
const fragment = ref('')
const editing = ref(false)
const moving = ref(false)
const path = ref('')
const body = ref('')
const dirty = computed(() => (editing.value && body.value !== (note.value?.body ?? ''))
  || (moving.value && path.value !== note.value?.path) || (editing.value && !note.value && !!path.value))
const saving = ref(false)
const reading = ref(false)
const loading = computed(() => reading.value || list.value?.loading)
const problem = ref('')
const conflict = ref(false)
const retryId = ref('')
const trashOpen = ref(false)
const { discardOpen, confirmDiscard, finishDiscard } = useDraftGuard(dirty, saving)
let read: AbortController | undefined
let disposed = false

function clear() {
  read?.abort()
  note.value = undefined
  editing.value = moving.value = reading.value = conflict.value = trashOpen.value = false
  problem.value = retryId.value = path.value = body.value = fragment.value = ''
}

function denied() {
  const draft = editing.value && dirty.value ? { body: body.value, path: note.value ? '' : path.value } : undefined
  list.value?.retire()
  clear()
  if (draft) {
    body.value = draft.body
    path.value = draft.path
    editing.value = true
    problem.value = 'Access changed. Your draft is still here. Save a new copy when access returns.'
    return
  }
  problem.value = 'This note is no longer available. Refresh the list to check access.'
}

async function readNote(id: string, heading = '') {
  clear()
  const { signal } = read = new AbortController()
  reading.value = true
  try {
    const result = await callOperation<NoteDetail>('note.get', { project_id: projectId, note_id: id }, { signal })
    if (signal.aborted) return
    note.value = result
    fragment.value = heading
    await nextTick()
    title.value?.focus()
  } catch (err) {
    if (signal.aborted) return
    if (err instanceof ApiError && [401, 403, 404].includes(err.status)) denied()
    else {
      problem.value = 'Could not open this note.'
      retryId.value = id
    }
  } finally {
    if (!signal.aborted) reading.value = false
  }
}

async function open(id: string, heading = '') {
  if (await confirmDiscard()) await readNote(id, heading)
}

async function allNotes(search?: string) {
  if (!await confirmDiscard()) return
  clear()
  if (search !== undefined) list.value?.filter(search, false)
  await nextTick()
  list.value?.focus()
}

async function create(target = '') {
  if (!await confirmDiscard()) return
  clear()
  path.value = target
  editing.value = true
}

function navigate(link: NoteLink) {
  if (link.note_id) void open(link.note_id, link.fragment)
  else if (link.status === 'ambiguous') void allNotes(link.target)
  else if (link.create_path) void create(link.create_path)
}

function edit() {
  body.value = note.value!.body
  path.value = note.value!.path
  problem.value = ''
  editing.value = true
}

function saveCopy() {
  path.value = note.value!.path.slice(0, -3) + ' copy.md'
  note.value = undefined
  conflict.value = false
  problem.value = ''
}

async function cancel() {
  if (!await confirmDiscard()) return
  if (!note.value) return clear()
  editing.value = moving.value = conflict.value = false
  problem.value = path.value = body.value = ''
  await nextTick()
  title.value?.focus()
}

async function commit(action: 'create' | 'update' | 'move' | 'trash' | 'restore') {
  if (saving.value) return
  const current = note.value
  if (action !== 'create' && !current) return
  saving.value = true
  conflict.value = false
  problem.value = ''
  trashOpen.value = false
  const existing = current ? { note_id: current.note_id, expected_etag: current.etag } : {}
  const args = {
    project_id: projectId, ...existing,
    ...((action === 'move' || action === 'create') ? { path: markdownPath(path.value) } : {}),
    ...((action === 'create' || action === 'update') ? { body: body.value } : {}),
  }
  try {
    const { data: result } = await callOperation<SchemaWriteEnvelopeNoteSummary>('note.' + action, args)
    if (disposed) return
    if (action === 'trash') {
      clear()
      list.value?.focus()
    } else {
      void readNote(result.note_id)
    }
    if (action === 'restore' || action === 'create') list.value?.filter('', false)
    else void list.value?.load()
  } catch (err) {
    if (err instanceof ApiError && [401, 403].includes(err.status)) denied()
    else {
      conflict.value = err instanceof ApiError && err.status === 409
      problem.value = err instanceof ApiError ? err.detail : 'Could not confirm the change. Check the saved version before retrying.'
    }
  } finally {
    saving.value = false
  }
}

function download() {
  if (!note.value) return
  const anchor = document.createElement('a')
  const url = URL.createObjectURL(new Blob([note.value.body], { type: 'text/markdown;charset=utf-8' }))
  anchor.href = url
  anchor.download = note.value.path.split('/').pop()!
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function refresh() {
  void list.value?.load()
  if (note.value && !editing.value && !moving.value) void readNote(note.value.note_id)
}

onBeforeRouteLeave(confirmDiscard)
onBeforeRouteUpdate(confirmDiscard)
onBeforeUnmount(() => {
  disposed = true
  read?.abort()
})
defineExpose({ loading, saving, editing, refresh, create })
</script>

<template>
  <div
    class="notes"
    :class="{ selected: note || editing || reading || problem }"
  >
    <div class="workspace">
      <NotesList
        ref="list"
        :project-id="projectId"
        :selected="note?.note_id"
        :disabled="saving"
        @select="open"
        @denied="denied"
      />
      <div class="sheet">
        <UiButton
          variant="ghost"
          size="sm"
          class="all-notes"
          icon-left="chevron-left"
          :disabled="saving"
          @click="allNotes()"
        >
          All notes
        </UiButton>
        <UiCallout
          v-if="problem"
          tone="warning"
        >
          {{ problem }}
          <UiButton
            v-if="retryId"
            variant="link"
            size="sm"
            @click="open(retryId)"
          >
            Retry
          </UiButton>
        </UiCallout>
        <NoteEditor
          v-if="editing"
          v-model:path="path"
          v-model:body="body"
          :project-id="projectId"
          :existing="!!note"
          :saving="saving"
          :conflict="conflict"
          @save="commit(note ? 'update' : 'create')"
          @copy="saveCopy"
          @denied="denied"
          @cancel="cancel"
        />
        <template v-else-if="note">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <h2
                ref="title"
                class="text-lg font-semibold"
                tabindex="-1"
              >
                {{ note.title }}
              </h2>
              <div class="text-xs text-fg-muted">
                {{ note.trashed ? 'Trash / ' : '' }}{{ note.path }}
              </div>
            </div>
            <div
              v-if="!moving"
              class="flex flex-wrap items-center gap-1"
            >
              <UiButton
                v-if="!note.trashed"
                size="sm"
                variant="primary"
                icon-left="edit"
                :disabled="saving"
                @click="edit"
              >
                Edit
              </UiButton>
              <UiButton
                v-else
                size="sm"
                variant="primary"
                :loading="saving"
                @click="commit('restore')"
              >
                Restore
              </UiButton>
              <UiButton
                size="sm"
                icon-left="save"
                @click="download"
              >
                Export Markdown
              </UiButton>
              <UiButton
                v-if="!note.trashed"
                size="sm"
                variant="ghost"
                :disabled="saving"
                @click="moving = true; path = note.path"
              >
                Move
              </UiButton>
              <UiButton
                v-if="!note.trashed"
                size="sm"
                icon-left="trash"
                icon-only
                aria-label="Move to trash"
                title="Move to trash"
                variant="ghost"
                :disabled="saving"
                @click="trashOpen = true"
              />
            </div>
          </div>
          <form
            v-if="moving"
            class="flex flex-wrap gap-2 items-end"
            @submit.prevent="commit('move')"
          >
            <UiFormField
              label="New path"
              class="grow"
            >
              <UiInput
                v-model="path"
                :disabled="saving"
                required
              />
            </UiFormField>
            <UiButton
              variant="ghost"
              :disabled="saving"
              @click="cancel"
            >
              Cancel
            </UiButton>
            <UiButton
              variant="primary"
              type="submit"
              :loading="saving"
              :disabled="!path.trim() || path === note.path"
            >
              Save path
            </UiButton>
          </form>
          <NoteReader
            :key="note.note_id"
            :note="note"
            :project-id="projectId"
            :fragment="fragment"
            @navigate="navigate"
            @denied="denied"
          />
        </template>
        <p
          v-else-if="reading"
          role="status"
          class="text-sm text-fg-muted"
        >
          Opening note…
        </p>
        <UiEmptyState
          v-else-if="!problem"
          icon="book"
          title="Select a note"
          description="Open a note from the list or start writing with New note."
        />
      </div>
    </div>
    <UiConfirmDialog
      :model-value="discardOpen"
      title="Discard unsaved changes?"
      description="Your changes will be lost."
      confirm-label="Discard changes"
      cancel-label="Keep editing"
      tone="danger"
      @confirm="finishDiscard(true)"
      @update:model-value="finishDiscard(false)"
    />
    <UiConfirmDialog
      v-model="trashOpen"
      title="Move note to trash?"
      :description="'You can restore ' + note?.path + ' from Trash.'"
      confirm-label="Move to trash"
      tone="danger"
      @confirm="commit('trash')"
    />
  </div>
</template>

<style scoped>
.notes { container: notes / inline-size; }
.workspace {
  display: grid;
  grid-template-columns: clamp(230px, 26%, 320px) minmax(0, 1fr);
  background: var(--panel);
  border: 1px solid var(--line-strong);
  border-radius: 16px;
  min-height: min(55vh, 530px);
  overflow-wrap: anywhere;
}
.sheet {
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-width: 0;
  padding: clamp(16px, 2cqi, 28px);
  border-left: 1px solid var(--line);
}
.all-notes { display: none; }
@container notes (max-width: 670px) {
  .workspace { display: block; min-height: 0; }
  .sheet { border: 0; }
  .selected nav, .notes:not(.selected) .sheet { display: none; }
  .all-notes { display: inline-flex; align-self: flex-start; }
}
</style>
