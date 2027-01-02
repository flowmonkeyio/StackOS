<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import type { SchemaPatternDetail } from '@/api'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiDialog, UiFormField, UiIcon, UiInput, UiTextarea } from '@/components/ui'
import type { PatternDraft, usePatterns } from '@/composables/usePatterns'
import { ApiError, formatApiError } from '@/lib/client'
import { copyTextToClipboard } from '@/lib/clipboard'
import { randomUUID } from '@/lib/uuid'

const props = defineProps<{
  entry: SchemaPatternDetail | null
  missing: boolean
  recovered: PatternDraft | null
  save: ReturnType<typeof usePatterns>['save']
}>()
const emit = defineEmits<{
  close: []
  saved: [id: number]
  reload: [draft: PatternDraft]
}>()

const title = computed(() => props.missing ? 'Unsaved draft' : props.entry ? 'Edit pattern' : 'Add pattern')
const original = props.entry
const initial = {
  key: original?.key ?? `pattern-${randomUUID()}`,
  title: original?.title ?? '',
  summary: original?.summary ?? '',
  body: original?.body ?? '',
  tags: original?.tags ?? [],
}
const draft = ref({ ...(props.recovered ?? initial) })
const tagText = ref(draft.value.tags.join(', '))
// The service permits commas inside freeform tags. Honor an existing tag at
// a field boundary before treating its commas as separators for new values.
const compound = draft.value.tags.filter(tag => tag.includes(',')).sort((a, b) => b.length - a.length)
const tags = computed(() => {
  if (tagText.value === draft.value.tags.join(', ')) return draft.value.tags
  const values: string[] = []
  let rest = tagText.value.trim()
  while (rest && values.length <= 50) {
    const known = compound.find(tag => {
      if (!rest.startsWith(tag)) return false
      const next = rest.slice(tag.length).trimStart()
      return !next || next.startsWith(',')
    })
    const end = rest.indexOf(',', known?.length ?? 0)
    const value = (end < 0 ? rest : rest.slice(0, end)).trim()
    if (value) values.push(value)
    if (end < 0) break
    rest = rest.slice(end + 1).trimStart()
  }
  return values
})
const dirty = computed(() => draft.value.title !== initial.title || draft.value.summary !== initial.summary
  || draft.value.body !== initial.body || tagText.value !== initial.tags.join(', '))
const dialog = ref<InstanceType<typeof UiDialog>>()
const preview = ref(false)
const saving = ref(false)
const conflict = ref(false)
const error = ref('')
const copyResult = ref('')
const submitted = ref(false)
const tagError = computed(() => {
  if (tags.value.length > 50) return 'Enter up to 50 tags.'
  if (tags.value.some(tag => Array.from(tag).length > 100)) return 'Use 100 characters or fewer per tag.'
  return ''
})
const titleError = computed(() => submitted.value && !draft.value.title.trim() ? 'Enter a title.' : '')
const bodyError = computed(() => submitted.value && !draft.value.body.trim() ? 'Enter Markdown guidance.' : '')

defineExpose({ dirty, saving, conflict })

let disposed = false
onBeforeUnmount(() => { disposed = true })
const positions = [0, 0]
async function changeMode(read: boolean) {
  const body = dialog.value?.body
  if (!body || preview.value === read) return
  positions[Number(preview.value)] = body.scrollTop
  preview.value = read
  await nextTick()
  body.scrollTop = positions[Number(read)] ?? 0
}

async function copyDraft() {
  const { title, summary, body } = draft.value
  copyResult.value = await copyTextToClipboard([title, summary, tagText.value, body].join('\n\n'))
    ? 'Draft copied.' : 'Could not copy. Select and copy the text in the fields.'
}

function snapshot() {
  return { ...draft.value, tags: [...tags.value] }
}

async function submit() {
  if (saving.value || conflict.value || props.missing) return
  submitted.value = true
  error.value = ''
  if (titleError.value || tagError.value || bodyError.value) {
    if (preview.value) void changeMode(false)
    return
  }
  saving.value = true
  try {
    const result = await props.save(snapshot(), original?.etag)
    if (disposed) return
    saving.value = false
    emit('saved', result.id)
  } catch (err) {
    if (disposed) return
    saving.value = false
    conflict.value = err instanceof ApiError && [409, 412].includes(err.status)
    error.value = conflict.value
      ? 'This pattern changed elsewhere. Your edits are kept.'
      : formatApiError(err)
    await nextTick()
    const body = dialog.value?.body
    if (body) {
      body.scrollTop = 0
      body.querySelector<HTMLElement>('[role="alert"]')?.focus({ preventScroll: true })
    }
  }
}
</script>

<template>
  <UiDialog
    ref="dialog"
    :model-value="true"
    :title="title"
    size="lg"
    layout="detail"
    @update:model-value="!saving && emit('close')"
  >
    <template #header>
      <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
        <h2 class="ui-dialog__title text-fg-strong">
          {{ title }}
        </h2>
        <div
          v-if="!missing"
          class="modes"
          role="group"
          aria-label="Guidance editor"
        >
          <button
            type="button"
            class="focus-ring"
            :aria-pressed="!preview"
            @click="changeMode(false)"
          >
            Write
          </button>
          <button
            type="button"
            class="focus-ring"
            :aria-pressed="preview"
            @click="changeMode(true)"
          >
            <UiIcon
              name="eye"
              class="size-4"
            />Preview Markdown
          </button>
        </div>
      </div>
    </template>
    <form
      id="pattern-editor"
      class="grid min-w-0 gap-4"
      novalidate
      @submit.prevent="submit"
    >
      <UiCallout
        v-if="error"
        role="alert"
        tabindex="-1"
        class="focus-ring"
        :tone="conflict || missing ? 'warning' : 'danger'"
        :title="missing ? 'Pattern not found' : conflict ? error : 'Could not save pattern'"
      >
        <template v-if="conflict || missing">
          <template v-if="missing">
            The original pattern is gone. Copy your draft before closing.
          </template>
          <template v-else>
            {{ entry ? 'Reload the latest version to review it. You can reopen this draft.' : 'Copy this draft before starting a new pattern.' }}
          </template>
          <div class="mt-2 flex flex-wrap gap-2">
            <UiButton
              size="sm"
              icon-left="copy"
              @click="copyDraft"
            >
              Copy draft
            </UiButton>
            <UiButton
              v-if="entry && !missing"
              size="sm"
              icon-left="refresh"
              @click="emit('reload', snapshot())"
            >
              Reload pattern
            </UiButton>
          </div>
          <span role="status">{{ copyResult }}</span>
        </template>
        <template v-else>
          {{ error }}
        </template>
      </UiCallout>
      <UiCallout
        v-else-if="recovered"
        tone="warning"
      >
        Review your draft before saving. It will replace the reloaded version.
      </UiCallout>
      <article
        v-if="preview && !missing"
        aria-label="Markdown preview"
        class="preview min-w-0"
      >
        <div class="grid gap-2 border-b border-subtle pb-4">
          <h2 class="text-lg font-semibold">
            {{ draft.title || 'Untitled pattern' }}
          </h2>
          <p
            v-if="draft.summary"
            class="text-fg-muted"
          >
            {{ draft.summary }}
          </p>
          <div
            v-if="tags.length"
            class="flex flex-wrap gap-2"
          >
            <span
              v-for="(tag, index) in tags"
              :key="index"
              class="rounded-xl bg-bg-sunken px-2 py-1 text-xs"
            >{{ tag }}</span>
          </div>
        </div>
        <MarkdownView
          :source="draft.body"
          empty-message="Choose Write to add Markdown guidance."
        />
      </article>
      <div
        v-show="!preview || missing"
        class="grid min-w-0 gap-4"
      >
        <UiFormField
          label="Title"
          required
          :error="titleError"
        >
          <UiInput
            v-model="draft.title"
            :readonly="missing"
            data-autofocus
            required
            :maxlength="200"
            :disabled="saving"
            placeholder="Give the pattern a clear name"
          />
        </UiFormField>
        <UiFormField label="Summary">
          <UiTextarea
            v-model="draft.summary"
            :readonly="missing"
            :rows="2"
            :max-rows="5"
            :maxlength="1000"
            :disabled="saving"
            placeholder="When should someone use this?"
          />
        </UiFormField>
        <UiFormField
          label="Tags"
          :error="tagError"
          :help="`Separate freeform tags with commas. ${tags.length} / 50`"
        >
          <UiTextarea
            v-model="tagText"
            :readonly="missing"
            :rows="1"
            :max-rows="4"
            :disabled="saving"
            placeholder="testing, user interface"
          />
        </UiFormField>
        <UiFormField
          label="Markdown guidance"
          input-id="pattern-copy"
          required
          :error="bodyError"
          help="Include examples and link to any technology the reader needs."
        >
          <UiTextarea
            v-model="draft.body"
            :readonly="missing"
            required
            class="guidance"
            :rows="10"
            :auto-resize="false"
            resize="vertical"
            :maxlength="200000"
            :disabled="saving"
            placeholder="Describe when this applies and include an example."
          />
        </UiFormField>
      </div>
    </form>
    <template #footer>
      <span
        class="progress mr-auto text-xs text-fg-muted"
        role="status"
      >{{ saving ? 'Saving pattern…' : dirty ? 'Unsaved changes' : 'No changes' }}</span>
      <UiButton
        variant="ghost"
        :disabled="saving"
        @click="emit('close')"
      >
        Cancel
      </UiButton>
      <UiButton
        variant="primary"
        type="submit"
        form="pattern-editor"
        :loading="saving"
        :disabled="conflict || missing"
      >
        Save pattern
      </UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.modes { display: flex; flex-wrap: wrap; gap: 2px; padding: 4px; border-radius: 22px; background: var(--soft); }
.modes button { display: flex; align-items: center; gap: 6px; padding: 7px 11px; font-size: 13px; font-weight: 500; color: var(--muted); border-radius: 22px; }
.modes button[aria-pressed=true] { background: var(--panel); color: var(--text); }
.modes button:hover { color: var(--text); }
.guidance { min-height: clamp(195px,32dvh,380px); font-family: var(--font-mono); line-height: 1.6; }
.preview { display: grid; gap: 1rem; overflow-wrap: anywhere; }
.preview :deep(.cs-markdown) { min-width: 0; overflow-x: auto; }
@media (max-width: 430px) {
  .progress { flex-basis: 100%; }
  .modes button { padding-inline: 8px; font-size: 12px; }
}
</style>
