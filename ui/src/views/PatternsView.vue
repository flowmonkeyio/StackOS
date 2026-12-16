<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import type { SchemaPatternDetail, SchemaPatternSummary } from '@/api'
import {
  UiButton, UiCallout, UiConfirmDialog, UiEmptyState, UiIcon, UiIconButton,
  UiLoadingState, UiPageHeader, UiPageShell,
} from '@/components/ui'
import { usePatterns, type PatternDraft } from '@/composables/usePatterns'
import { ApiError, formatApiError } from '@/lib/client'
import PatternCatalog from './patterns/PatternCatalog.vue'
import PatternEditor from './patterns/PatternEditor.vue'
import PatternReader from './patterns/PatternReader.vue'
import PatternTags from './patterns/PatternTags.vue'

const route = useRoute()
const router = useRouter()
const patterns = usePatterns()
const { page, loading, error, tags, detail, detailLoading, detailError, detailChecked, missing } = patterns
const selectedId = computed(() => route.params.patternId ? Number(route.params.patternId) : null)
const canAdd = computed(() => !!page.value && !loading.value && !error.value)
const canEdit = computed(() => !!detail.value && !detailLoading.value && !detailError.value)
const catalog = ref<InstanceType<typeof PatternCatalog>>()
const editor = ref<InstanceType<typeof PatternEditor>>()
const editButton = ref<InstanceType<typeof UiButton>>()
const editing = ref(false)
const recovered = ref<PatternDraft | null>(null)
const discardOpen = ref(false)
const dirty = computed(() => editing.value ? editor.value?.dirty : !!recovered.value)
let discardResolve: ((value: boolean) => void) | null = null
const picker = ref<{ title?: string; options: string[] } | null>(null)
const deleteTarget = ref<SchemaPatternDetail | null>(null)
const deleting = ref(false)
const deleteError = ref('')
const deleteConflict = ref(false)
let disposed = false
let completed = false
let requestedTags: string[] | null = null
let origin: { id: number; x: number; y: number } | null = null

function confirmDiscard(): Promise<boolean> {
  if (editor.value?.saving || deleting.value || discardResolve) return Promise.resolve(false)
  if (!dirty.value || completed) return Promise.resolve(true)
  discardOpen.value = true
  return new Promise(resolve => { discardResolve = resolve })
}

function finishDiscard(discard: boolean) {
  discardOpen.value = false
  discardResolve?.(discard)
  discardResolve = null
}

async function closeEditor() {
  if (!await confirmDiscard()) return
  const conflict = editor.value?.conflict
  editing.value = false
  recovered.value = null
  if (conflict && detail.value) await reloadEditorDetail()
}

async function reloadEditorDetail() {
  await refreshDetail()
  await nextTick()
  if (!disposed && document.activeElement === document.body) editButton.value?.$el.focus({ preventScroll: true })
}

async function reloadDraft(draft: PatternDraft) {
  editing.value = false
  recovered.value = draft
  patterns.invalidatePage()
  await reloadEditorDetail()
}

async function saved(id: number) {
  recovered.value = null
  patterns.invalidatePage()
  if (selectedId.value !== id) {
    // Let the shared history owner use the still-open dialog visit for
    // navigation. Closing it first would race an asynchronous browser Back.
    completed = true
    await router.push(`/patterns/${id}`)
    completed = false
  } else {
    editing.value = false
    await patterns.select(null)
    if (!disposed) await patterns.select(id)
  }
}

function requestDelete() {
  if (!canEdit.value) return
  deleteTarget.value = detail.value
  deleteError.value = ''
  deleteConflict.value = false
}

async function remove() {
  if (!deleteTarget.value || deleting.value) return
  if (deleteConflict.value) {
    deleteTarget.value = null
    await refreshDetail()
    return
  }
  deleting.value = true
  deleteError.value = ''
  try {
    await patterns.remove(deleteTarget.value)
    if (disposed) return
    patterns.invalidatePage()
    deleting.value = false
    await router.push('/patterns')
  } catch (err) {
    if (disposed) return
    deleting.value = false
    deleteConflict.value = err instanceof ApiError && [409, 412].includes(err.status)
    deleteError.value = deleteConflict.value
      ? 'This pattern changed elsewhere. Reload and check the latest version before deleting it.'
      : formatApiError(err)
    if (deleteConflict.value) detailError.value = deleteError.value
  }
}

function showTags(row?: Pick<SchemaPatternSummary, 'title' | 'tags'>) {
  picker.value = row ? { title: row.title, options: row.tags }
    : { options: page.value?.items.flatMap(item => item.tags) ?? [] }
}

async function applyTags(values: string[]) {
  if (selectedId.value !== null) {
    if (requestedTags) return
    requestedTags = values
    const failure = await router.push('/patterns')
    requestedTags = null
    if (failure || disposed) return
  } else {
    picker.value = null
    void patterns.filter({ tags: values })
  }
  await nextTick()
  catalog.value?.focus()
}

function toggleTag(tag: string) {
  if (selectedId.value === null && tags.value.includes(tag)) {
    void applyTags(tags.value.filter(value => value !== tag))
  } else if (tags.value.includes(tag)) void applyTags(tags.value)
  else if (tags.value.length < 50) void applyTags([...tags.value, tag])
  else if (detail.value) showTags(detail.value)
}

function backToPatterns() {
  if (origin) router.back()
  else void router.replace('/patterns')
}

async function refreshDetail() {
  await patterns.select(selectedId.value)
}

async function visit() {
  const id = selectedId.value
  if (id !== null) {
    origin = catalog.value && page.value?.items.some(item => item.id === id)
      ? { id, x: window.scrollX, y: window.scrollY } : null
    if (loading.value) patterns.invalidatePage()
    if (window.scrollX || window.scrollY) window.scrollTo(0, 0)
    await refreshDetail()
    return
  }
  const returning = origin
  origin = null
  void patterns.select(null)
  if (requestedTags) {
    void patterns.filter({ tags: requestedTags })
    if (window.scrollX || window.scrollY) window.scrollTo(0, 0)
    return
  }
  if (!page.value && !loading.value) await patterns.load()
  await nextTick()
  if (disposed || selectedId.value !== null || !returning) return
  catalog.value?.focus(returning.id)
  if (window.scrollX !== returning.x || window.scrollY !== returning.y) window.scrollTo(returning.x, returning.y)
}

function beforeUnload(event: BeforeUnloadEvent) {
  if (!dirty.value && !editor.value?.saving && !deleting.value) return
  event.preventDefault()
  event.returnValue = ''
}

onBeforeRouteLeave(confirmDiscard)
onBeforeRouteUpdate(confirmDiscard)
const stop = router.afterEach((to, from, failure) => {
  if (failure || to.matched.at(-1) !== from.matched.at(-1)) return
  editing.value = false
  recovered.value = null
  deleteTarget.value = null
  picker.value = null
  if (to.params.patternId !== from.params.patternId) void visit()
})
onMounted(() => {
  void visit()
  window.addEventListener('beforeunload', beforeUnload)
})
onBeforeUnmount(() => {
  disposed = true
  stop()
  window.removeEventListener('beforeunload', beforeUnload)
  discardResolve?.(false)
})
</script>

<template>
  <UiPageShell>
    <PatternCatalog
      v-if="selectedId === null"
      ref="catalog"
      :patterns="patterns"
      :can-add="canAdd"
      @add="canAdd && (editing = true)"
      @tags="showTags"
      @tag="toggleTag"
    />
    <template v-else>
      <UiPageHeader
        class="detail-header"
        :title="detail?.title ?? 'Pattern detail'"
        :description="detail?.summary"
        show-breadcrumbs
      >
        <template #breadcrumbs>
          <UiButton
            size="sm"
            variant="link"
            icon-left="chevron-left"
            @click="backToPatterns"
          >
            Back to Patterns
          </UiButton>
        </template>
        <template #actions>
          <UiIconButton
            aria-label="Refresh pattern"
            title="Refresh pattern"
            :loading="detailLoading"
            @click="refreshDetail"
          >
            <UiIcon
              name="refresh"
              class="size-5"
            />
          </UiIconButton>
          <template v-if="detail">
            <UiButton
              variant="danger-ghost"
              icon-left="trash"
              :disabled="!canEdit || !!recovered"
              @click="requestDelete"
            >
              Delete pattern
            </UiButton>
            <UiButton
              ref="editButton"
              variant="primary"
              icon-left="edit"
              :disabled="!canEdit"
              @click="canEdit && (editing = true)"
            >
              Edit pattern
            </UiButton>
          </template>
        </template>
      </UiPageHeader>
      <UiLoadingState
        v-if="detailLoading && !detail"
        class="surface"
        shape="detail"
        label="Loading pattern…"
      />
      <span
        v-if="detailLoading && detail"
        role="status"
        class="sr-only"
      >Refreshing pattern…</span>
      <UiCallout
        v-if="detailError"
        role="alert"
        :tone="detail ? 'warning' : 'danger'"
        :title="detail ? 'Could not refresh pattern' : 'Could not load pattern'"
      >
        {{ detailError }} <span v-if="detail">Last checked {{ detailChecked }}.</span>
        <template #actions>
          <UiButton
            size="sm"
            @click="refreshDetail"
          >
            Retry
          </UiButton>
        </template>
      </UiCallout>
      <UiEmptyState
        v-if="missing"
        class="surface"
        title="Pattern not found"
        description="This pattern may have been deleted."
      />
      <UiCallout
        v-if="recovered"
        tone="warning"
      >
        There are unsaved changes to this pattern.
        <template #actions>
          <UiButton
            size="sm"
            :disabled="!canEdit"
            @click="editing = true"
          >
            Reopen draft
          </UiButton>
        </template>
      </UiCallout>
      <PatternReader
        v-if="detail"
        :key="detail.etag"
        :entry="detail"
        @tag="toggleTag"
        @all="showTags(detail)"
      />
    </template>

    <PatternTags
      v-if="picker"
      :current="tags"
      :options="picker.options"
      :title="picker.title"
      :from-detail="selectedId !== null"
      @close="picker = null"
      @apply="applyTags"
    />
    <PatternEditor
      v-if="editing"
      ref="editor"
      :entry="detail"
      :recovered="recovered"
      :save="patterns.save"
      @saved="saved"
      @reload="reloadDraft"
      @close="closeEditor"
    />
    <UiConfirmDialog
      :model-value="discardOpen"
      title="Discard changes?"
      description="Your unsaved pattern edits will be lost."
      cancel-label="Keep editing"
      confirm-label="Discard changes"
      tone="danger"
      @update:model-value="finishDiscard(false)"
      @confirm="finishDiscard(true)"
    />
    <UiConfirmDialog
      :model-value="!!deleteTarget"
      title="Delete pattern?"
      :description="deleteTarget ? `Remove “${deleteTarget.title}” from Patterns for every project in this installation?${deleteTarget.source !== 'custom' ? ' This deletion persists across software updates.' : ''}` : ''"
      :confirm-label="deleteConflict ? 'Reload pattern' : 'Delete pattern'"
      :tone="deleteConflict ? 'primary' : 'danger'"
      :loading="deleting"
      @update:model-value="!deleting && (deleteTarget = null)"
      @confirm="remove"
    >
      <UiCallout
        v-if="deleteError"
        role="alert"
        :tone="deleteConflict ? 'warning' : 'danger'"
        title="Could not delete pattern"
      >
        {{ deleteError }}
      </UiCallout>
    </UiConfirmDialog>
  </UiPageShell>
</template>

<style scoped>
.detail-header { overflow-wrap: anywhere; }
.surface { background: var(--panel); border-radius: var(--radius); }
</style>
