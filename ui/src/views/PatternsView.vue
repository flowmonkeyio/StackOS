<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import type { SchemaPatternDetail, SchemaPatternSummary } from '@/api'
import {
  UiButton, UiCallout, UiConfirmDialog, UiDialog, UiEmptyState, UiIcon, UiIconButton,
  UiLoadingState, UiPageHeader, UiPageShell, UiTextarea,
} from '@/components/ui'
import { usePatterns, type PatternDraft } from '@/composables/usePatterns'
import { ApiError, formatApiError } from '@/lib/client'
import PatternCatalog from './patterns/PatternCatalog.vue'
import PatternEditor from './patterns/PatternEditor.vue'
import PatternReader from './patterns/PatternReader.vue'
import PatternTags from './patterns/PatternTags.vue'

const route = useRoute()
const router = useRouter()
const patterns = usePatterns(loseAccess)
const { page, loading, error, tags, detail, detailLoading, detailError, detailChecked, missing } = patterns
const selectedId = computed(() => route.params.patternId ? Number(route.params.patternId) : null)
const canAdd = computed(() => !!page.value && !loading.value && !error.value)
const canEdit = computed(() => !!detail.value && !detailLoading.value && !detailError.value)
const catalog = ref<InstanceType<typeof PatternCatalog>>()
const editor = ref<InstanceType<typeof PatternEditor>>()
const editButton = ref<InstanceType<typeof UiButton>>()
const backButton = ref<InstanceType<typeof UiButton>>()
const editing = ref(false)
const recovered = ref<PatternDraft | null>(null)
const viewingDraft = ref(false)
const recoveredText = computed(() => {
  const draft = recovered.value
  return draft ? [draft.title, draft.summary, draft.tags.join(', '), draft.body].join('\n\n') : ''
})
const discardOpen = ref(false)
const dirty = computed(() => editing.value ? editor.value?.dirty : !!recovered.value)
let discardResolve: ((value: boolean) => void) | null = null
const pickerId = ref<number | 'catalog' | null>(null)
const picker = computed(() => {
  if (pickerId.value === null) return null
  if (pickerId.value === 'catalog') return page.value && { title: undefined, options: page.value.items.flatMap(item => item.tags) }
  const row = selectedId.value === null ? page.value?.items.find(item => item.id === pickerId.value) : detail.value
  return row && row.id === pickerId.value ? { title: row.title, options: row.tags } : null
})
const deleteTarget = ref<SchemaPatternDetail | null>(null)
const deleting = ref(false)
const deleteError = ref('')
const deleteConflict = ref(false)
let disposed = false
let completed = false
let requestedTags: string[] | null = null
let origin: { id: number; x: number; y: number } | null = null

function closeDialogs() {
  editing.value = false
  recovered.value = null
  viewingDraft.value = false
  deleteTarget.value = null
  pickerId.value = null
}

function loseAccess() {
  closeDialogs()
  finishDiscard(false)
  origin = null
  requestedTags = null
}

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
  if (missing.value) await focusBack()
  if (conflict && detail.value) await reloadEditorDetail()
}

// A deleted pattern no longer has the Edit or Delete opener to return to.
async function focusBack() {
  await nextTick()
  if (missing.value && document.activeElement === document.body) backButton.value?.$el.focus()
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
    deleting.value = false
    if (disposed || !deleteTarget.value) return
    if (missing.value) {
      deleteTarget.value = null
      await focusBack()
      return
    }
    deleteConflict.value = err instanceof ApiError && [409, 412].includes(err.status)
    deleteError.value = deleteConflict.value
      ? 'This pattern changed elsewhere. Reload and check the latest version before deleting it.'
      : formatApiError(err)
    if (deleteConflict.value) detailError.value = deleteError.value
  }
}

function showTags(row?: Pick<SchemaPatternSummary, 'id'>) {
  pickerId.value = row?.id ?? 'catalog'
}

async function applyTags(values: string[]) {
  if (selectedId.value !== null) {
    if (requestedTags) return
    requestedTags = values
    const failure = await router.push('/patterns')
    requestedTags = null
    if (failure || disposed) return
  } else {
    pickerId.value = null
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

function refreshDetail() {
  return patterns.select(selectedId.value)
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
  closeDialogs()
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
            ref="backButton"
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
        role="status"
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
            v-if="canEdit"
            size="sm"
            @click="editing = true"
          >
            Reopen draft
          </UiButton>
          <UiButton
            v-else
            size="sm"
            @click="viewingDraft = true"
          >
            View draft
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
      @close="pickerId = null"
      @vue:before-unmount="pickerId = null"
      @apply="applyTags"
    />
    <UiDialog
      v-if="viewingDraft && recovered"
      :model-value="true"
      title="Unsaved draft"
      size="lg"
      description="Copy your edits before leaving. This draft is only available on this page."
      @update:model-value="viewingDraft = false"
    >
      <UiTextarea
        :model-value="recoveredText"
        aria-label="Unsaved pattern draft"
        readonly
        data-autofocus
        :auto-resize="false"
        :rows="12"
      />
      <template #footer>
        <UiButton
          variant="primary"
          @click="viewingDraft = false"
        >
          Close
        </UiButton>
      </template>
    </UiDialog>
    <PatternEditor
      v-if="editing"
      ref="editor"
      :entry="detail"
      :missing="missing"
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
