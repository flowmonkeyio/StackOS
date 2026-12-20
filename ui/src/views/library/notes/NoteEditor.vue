<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiFormField, UiInput, UiTextarea } from '@/components/ui'
import { callOperation } from '@/lib/operations'
import { ApiError } from '@/lib/client'
import type { SchemaNotePage as NotePage } from '@/api'
import { markdownPath, noteMarkdown, splitProperties } from './viewModel'

const props = defineProps<{ projectId: number; existing: boolean; saving: boolean; conflict: boolean }>()
const emit = defineEmits<{ save: []; cancel: []; copy: []; denied: [] }>()
const path = defineModel<string>('path', { required: true })
const body = defineModel<string>('body', { required: true })
const preview = ref(false)
const form = ref<HTMLFormElement>()
const render = noteMarkdown([])
const encoder = new TextEncoder()
const tooLarge = computed(() => encoder.encode(body.value).length > 65536)
const tooLong = computed(() => encoder.encode(markdownPath(path.value)).length > 240)
const valid = computed(() => (props.existing || path.value.trim()) && !tooLarge.value && !tooLong.value)
const options = ref<NotePage['items']>([])
const cursor = ref(0)
const first = ref(0)
const active = ref(0)
let lookup: AbortController | undefined
let timeout: ReturnType<typeof setTimeout> | undefined

function resetOptions() {
  lookup?.abort()
  clearTimeout(timeout)
  options.value = []
  active.value = 0
}

function suggest(event: Event) {
  const el = event.target as HTMLTextAreaElement
  resetOptions()
  const start = el.selectionStart
  if (start !== el.selectionEnd) return
  const match = /\[\[([^\][\n|#]{0,240})$/.exec(el.value.slice(0, start))
  if (!match) return
  const query = match[1].trim().toLowerCase()
  cursor.value = start
  first.value = start - match[0].length
  const { signal } = lookup = new AbortController()
  timeout = setTimeout(async () => {
    try {
      const candidates: NotePage['items'] = []
      let offset = 0
      while (!signal.aborted && candidates.length < 6) {
        const result = await callOperation<NotePage>('note.search', { project_id: props.projectId, query, trash: false, limit: 100, offset }, { signal })
        candidates.push(...result.items.filter(item => [item.path, ...item.aliases].some(name => name.toLowerCase().includes(query))))
        offset += result.items.length
        if (!result.items.length || offset >= result.total) break
      }
      if (!signal.aborted) options.value = candidates.slice(0, 6)
    } catch (err) {
      // An unanswered suggestion must not prevent writing or change the draft.
      if (signal.aborted) return
      resetOptions()
      if (err instanceof ApiError && [401, 403].includes(err.status)) emit('denied')
    }
  }, 120)
}

async function insert(item: NotePage['items'][number]) {
  const el = form.value?.querySelector('textarea')
  if (!el || el.selectionStart !== cursor.value || el.selectionEnd !== cursor.value) return resetOptions()
  const link = '[[' + item.path + ']]'
  const end = cursor.value + (body.value.startsWith(']]', cursor.value) ? 2 : 0)
  body.value = body.value.slice(0, first.value) + link + body.value.slice(end)
  const next = first.value + link.length
  resetOptions()
  await nextTick()
  el.focus()
  el.setSelectionRange(next, next)
}

function keyboard(ev: KeyboardEvent) {
  if (ev.isComposing) return
  if (ev.key === 's' && (ev.ctrlKey || ev.metaKey)) {
    ev.preventDefault()
    if (valid.value && !props.saving) emit('save')
  }
  const count = options.value.length
  if (!count || !(ev.target instanceof HTMLTextAreaElement)) return
  if (ev.key === 'Escape') resetOptions()
  else if (ev.key === 'ArrowDown') active.value = (active.value + 1) % count
  else if (ev.key === 'ArrowUp') active.value = (active.value + count - 1) % count
  else if (ev.key === 'Enter') void insert(options.value[active.value])
  else {
    resetOptions()
    return
  }
  ev.preventDefault()
}

onMounted(() => form.value?.querySelector<HTMLElement>(props.existing || path.value ? 'textarea' : 'input')?.focus())
onBeforeUnmount(resetOptions)
</script>

<template>
  <form
    ref="form"
    class="grid min-w-0 gap-4"
    @submit.prevent="valid && emit('save')"
    @keydown="keyboard"
  >
    <div class="flex flex-wrap items-center gap-2">
      <h2 class="mr-auto min-w-0 font-semibold">
        {{ existing ? path : 'New note' }}
      </h2>
      <UiButton
        size="sm"
        variant="ghost"
        :disabled="saving"
        @click="emit('cancel')"
      >
        Cancel
      </UiButton>
      <UiButton
        size="sm"
        variant="primary"
        type="submit"
        :disabled="!valid"
        :loading="saving"
      >
        Save note
      </UiButton>
    </div>
    <UiCallout
      v-if="conflict"
      tone="warning"
    >
      Your draft is still here. Save it at a different path to keep both versions.
      <UiButton
        v-if="existing"
        size="sm"
        variant="link"
        @click="emit('copy')"
      >
        Save a copy
      </UiButton>
    </UiCallout>
    <UiFormField
      v-if="!existing"
      label="Note path"
      help="Use / for folders. The .md extension is added automatically."
      :error="tooLong ? 'Choose a shorter path (240 bytes or fewer).' : null"
    >
      <UiInput
        v-model="path"
        aria-label="Note path"
        required
        placeholder="Research/Launch brief"
        :disabled="saving"
      />
    </UiFormField>
    <div class="flex items-center justify-between gap-2">
      <label
        for="note-source"
        class="text-sm font-medium"
      >{{ preview ? 'Preview' : 'Markdown' }}</label>
      <UiButton
        size="sm"
        variant="ghost"
        :icon-left="preview ? 'edit' : 'eye'"
        @click="resetOptions(); preview = !preview"
      >
        {{ preview ? 'Write' : 'Preview' }}
      </UiButton>
    </div>
    <MarkdownView
      v-if="preview"
      :source="splitProperties(body).markdown"
      :render-markdown="render"
      class="min-h-64"
    />
    <div
      v-else
      class="min-w-0 space-y-2"
    >
      <UiTextarea
        id="note-source"
        v-model="body"
        :disabled="saving"
        :rows="14"
        :max-rows="28"
        aria-label="Markdown"
        aria-describedby="note-help"
        placeholder="Start writing…"
        class="font-mono"
        @input="suggest"
        @click="suggest"
      />
      <div
        v-if="options.length"
        role="group"
        aria-label="Link suggestions"
        class="grid gap-1"
      >
        <span
          class="sr-only"
          aria-live="polite"
        >{{ options[active].path }}</span>
        <button
          v-for="(item, index) of options"
          :key="item.note_id"
          class="rounded-sm px-2 py-1 text-left text-sm hover:bg-bg-sunken"
          :class="{ 'bg-bg-sunken font-semibold': active === index }"
          type="button"
          :disabled="saving"
          @mousedown.prevent
          @click="insert(item)"
        >
          {{ item.path }}
        </button>
      </div>
      <p
        id="note-help"
        class="text-xs text-fg-muted"
      >
        Type [[ to link a note. Add #tags inline or properties in YAML at the top.
      </p>
    </div>
    <UiCallout
      v-if="tooLarge"
      tone="warning"
    >
      Reduce this note to 64 KiB or less to save it.
    </UiCallout>
  </form>
</template>
