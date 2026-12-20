<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiIcon } from '@/components/ui'
import { ApiError } from '@/lib/client'
import { copyTextToClipboard } from '@/lib/clipboard'
import { callOperation } from '@/lib/operations'
import { excerpt, noteMarkdown, splitProperties } from './viewModel'
import type { SchemaNoteDetail as NoteDetail, SchemaNoteLink as NoteLink, SchemaNoteLinks as NoteLinks } from '@/api'

const props = defineProps<{ projectId: number; note: NoteDetail; fragment: string }>()
const emit = defineEmits<{ navigate: [link: NoteLink]; denied: []; filterTag: [tag: string]; reload: [] }>()
const links = ref<NoteLinks>()
const changed = ref(false)
const error = ref(false)
const loading = ref(false)
const pageSize = 50
const more = computed(() => links.value && (
  links.value.outgoing.length < links.value.outgoing_total ||
  links.value.backlinks.length < links.value.backlinks_total
))
const article = ref<HTMLElement>()
const nav = ref<HTMLElement>()
const outline = ref<{ name: string; level: number; sourceIndex: number | undefined }[]>([])
const current = ref<number>()
const missingHeading = ref('')
const content = computed(() => splitProperties(props.note.body))
const render = computed(() => noteMarkdown(links.value?.outgoing ?? []))
const request = new AbortController()

async function load() {
  if (loading.value) return
  loading.value = true
  error.value = false
  const prior = links.value
  try {
    const result = await callOperation<NoteLinks>('note.links', {
      project_id: props.projectId, note_id: props.note.note_id, limit: pageSize,
      offset: prior ? Math.max(prior.outgoing.length, prior.backlinks.length) : 0,
    }, { signal: request.signal })
    if (request.signal.aborted) return
    if ('source_etag' in result && result.source_etag !== props.note.etag) {
      links.value = undefined
      changed.value = true
      return
    }
    links.value = prior ? {
      ...result,
      outgoing: [...prior.outgoing, ...result.outgoing],
      backlinks: [...prior.backlinks, ...result.backlinks],
    } : result
  } catch (err) {
    if (request.signal.aborted) return
    if (err instanceof ApiError && [401, 403, 404].includes(err.status)) emit('denied')
    else error.value = true
  } finally {
    loading.value = false
    await nextTick()
    readOutline()
  }
}

function follow(ev: MouseEvent) {
  const index = (ev.target as HTMLElement).closest<HTMLElement>('[data-note-index]')?.dataset.noteIndex
  if (!index) return
  const link = links.value?.outgoing[Number(index)]
  if (link) emit('navigate', link)
}

function headings() {
  return Array.from(article.value?.querySelectorAll<HTMLElement>('.cs-markdown :is(h1,h2,h3,h4,h5,h6)') ?? [])
    .filter(node => node.textContent?.trim())
}

// Resolving link labels can replace the rendered Markdown. Keep the selected
// occurrence, even when two headings have identical text.
function readOutline() {
  const nodes = headings()
  const base = Math.min(...nodes.map(el => Number(el.tagName[1])))
  // Markdown parsers can omit blank headings or keep an empty entry. Skip
  // invisible anchors in both lists but preserve the saved citation number.
  const saved = props.note.headings.flatMap((name, i) => name.trim() ? [i] : [])
  outline.value = nodes.map((el, index) => {
    el.toggleAttribute('data-current', current.value === index)
    const name = el.textContent!.trim()
    let sourceIndex: number | undefined = saved[index]
    if (saved.length !== nodes.length) {
      const match = props.note.headings.indexOf(name)
      sourceIndex = match >= 0 && match === props.note.headings.lastIndexOf(name) ? match : undefined
    }
    return { name, sourceIndex, level: Number(el.tagName[1]) - base }
  })
}

function jump(index: number) {
  const nodes = headings()
  const el = nodes[index]
  if (!el) return
  current.value = index
  missingHeading.value = ''
  copied.value = ''
  nodes.forEach(node => node.toggleAttribute('data-current', node === el))
  el.tabIndex = -1
  el.focus({ preventScroll: true })
  el.scrollIntoView?.({ block: 'start' })
}

const copied = ref('')
async function copyReference() {
  const index = current.value
  const sourceIndex = index === undefined ? undefined : outline.value[index]?.sourceIndex
  const reference = JSON.stringify({
    project_id: props.projectId, note_id: props.note.note_id, path: props.note.path,
    heading: sourceIndex === undefined ? undefined : props.note.headings[sourceIndex],
    heading_number: sourceIndex === undefined ? undefined : sourceIndex + 1,
    etag: props.note.etag,
  })
  const ok = await copyTextToClipboard(reference)
  if (current.value === index) copied.value = ok ? 'Reference copied' : reference
}

onBeforeUnmount(() => request.abort())
onMounted(async () => {
  readOutline()
  if (!props.note.trashed) await load()
  if (props.fragment && current.value === undefined && !request.signal.aborted) {
    const key = props.fragment.normalize().toUpperCase()
    const index = outline.value.findIndex(({ name, sourceIndex }) =>
      (sourceIndex === undefined ? name : props.note.headings[sourceIndex]).normalize().toUpperCase() === key)
    if (index >= 0) jump(index)
    else missingHeading.value = props.fragment
  }
})
</script>

<template>
  <div class="note-content">
    <article
      ref="article"
      class="min-w-0 space-y-3"
      @click="follow"
    >
      <div class="flex flex-wrap items-center gap-2">
        <button
          v-for="tag in note.tags"
          :key="tag"
          type="button"
          class="note-tag"
          :aria-label="'Filter by #' + tag"
          :title="'Filter by #' + tag"
          @click="emit('filterTag', tag)"
        >
          #{{ tag }}
        </button>
        <div class="reader-tools flex flex-wrap items-center gap-1">
          <UiButton
            v-if="outline.length && !note.trashed"
            class="show-outline"
            size="sm"
            variant="ghost"
            icon-left="chevron-down"
            @click="nav?.querySelector('button')?.focus()"
          >
            Outline
          </UiButton>
          <UiButton
            size="sm"
            variant="ghost"
            icon-left="copy"
            @click="copyReference"
          >
            Copy reference
          </UiButton>
        </div>
      </div>
      <p
        v-if="copied"
        class="text-xs text-fg-muted"
        role="status"
      >
        <span v-if="copied !== 'Reference copied'">Copy this reference manually. </span>
        <span class="select-all">{{ copied }}</span>
      </p>
      <UiCallout
        v-if="changed"
        tone="warning"
      >
        This note changed. Reload to see the latest text and links.
        <UiButton
          size="sm"
          variant="link"
          @click="emit('reload')"
        >
          Reload note
        </UiButton>
      </UiCallout>
      <UiCallout
        v-if="missingHeading"
        tone="warning"
      >
        Could not find the heading “{{ missingHeading }}” in this note.
      </UiCallout>
      <details
        v-if="content.properties"
        class="text-sm text-fg-muted"
      >
        <summary class="cursor-pointer">
          Properties
        </summary>
        <pre class="mt-2 whitespace-pre-wrap">{{ content.properties }}</pre>
      </details>
      <MarkdownView
        :source="content.markdown"
        :render-markdown="render"
        empty-message="This note is empty."
      />
    </article>
    <aside
      v-if="!note.trashed"
      ref="nav"
      aria-label="Note navigation"
      class="note-navigation"
    >
      <section v-if="outline.length">
        <h3>Outline</h3>
        <button
          v-for="(heading, index) in outline"
          :key="index"
          type="button"
          :aria-current="current === index ? 'location' : undefined"
          :style="{ paddingInlineStart: (8 + 12 * Math.min(heading.level, 3)) + 'px' }"
          @click="jump(index)"
        >
          {{ heading.name }}
        </button>
      </section>
      <section v-if="links?.outgoing.length">
        <h3>Links</h3>
        <button
          v-for="(link, index) in links.outgoing"
          :key="index"
          type="button"
          :aria-label="link.create_path ? 'Create ' + link.target + (link.fragment ? '#' + link.fragment : '') : undefined"
          :disabled="!link.note_id && !link.create_path && link.status !== 'ambiguous'"
          @click="emit('navigate', link)"
        >
          <span v-if="link.status === 'ambiguous'">Find </span>
          <span v-else-if="link.create_path">Create </span>
          <span v-else-if="!link.note_id">Unavailable </span>
          <UiIcon
            v-else
            name="link"
            class="inline size-3.5 mr-1"
          />
          {{ link.target }}{{ link.fragment ? '#' + link.fragment : '' }}
          <small v-if="link.status === 'missing' && link.note_id">Heading missing</small>
          <small v-if="link.status === 'missing' && !link.note_id && !link.create_path">Check Trash or update the link.</small>
        </button>
      </section>
      <section v-if="links">
        <h3>Backlinks</h3>
        <p
          v-if="!links.backlinks.length"
          class="text-xs text-fg-muted"
        >
          No notes link here yet.
        </p>
        <button
          v-for="(link, index) in links.backlinks"
          :key="index"
          type="button"
          @click="emit('navigate', { ...link, fragment: '' })"
        >
          <span class="sr-only">Backlink from </span>{{ link.path }}
          <small v-if="link.fragment">{{ link.status === 'missing' ? 'Missing heading' : 'Links to' }} “{{ link.fragment }}”</small>
          <small>{{ excerpt(link.context) }}</small>
        </button>
      </section>
      <UiCallout
        v-if="error"
        tone="warning"
      >
        Could not load links.
        <UiButton
          size="sm"
          variant="link"
          @click="load"
        >
          Retry
        </UiButton>
      </UiCallout>
      <UiButton
        v-else-if="more"
        size="sm"
        :loading="loading"
        @click="load"
      >
        Load more links
      </UiButton>
      <p
        v-else-if="loading"
        role="status"
        class="text-xs text-fg-muted"
      >
        Loading links…
      </p>
    </aside>
  </div>
</template>

<style scoped>
.note-content { display: grid; gap: 24px; grid-template-columns: minmax(0, 1fr); }
.note-tag {
  max-width: 100%;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: 100px;
  background: var(--soft);
  color: var(--color-fg-link);
  font-size: 13px;
  cursor: pointer;
}
.note-tag:hover { background: var(--hover); text-decoration: underline; }
article :deep([data-current]) {
  scroll-margin-top: 24px;
  border-radius: 4px;
  background: var(--soft);
  text-decoration: underline;
  text-underline-offset: 4px;
  text-decoration-thickness: 1px;
}
article :deep([data-current]:focus) { outline: 2px solid var(--focus); outline-offset: 3px; }
article :deep([data-note-index]) {
  text-align: inherit;
  color: var(--color-fg-link);
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
}
article :deep(ul) { list-style: disc; }
article :deep(ol) { list-style: decimal; }
article :deep(table) { display: block; overflow-x: auto; }
article :deep(:is(th, td)) { border: 1px solid var(--line); padding: 6px; }
.note-navigation {
  min-width: 0;
  border-top: 1px solid var(--line);
  padding-top: 16px;
  display: grid;
  gap: 20px;
  align-content: start;
}
.note-navigation h3 { color: var(--muted); font-size: 12px; font-weight: 600; margin-bottom: 6px; }
.note-navigation button {
  display: block;
  min-height: 34px;
  padding: 6px 8px;
  width: 100%;
  border-radius: 6px;
  text-align: left;
  font-size: 13px;
  cursor: pointer;
}
.note-navigation small { display: block; color: var(--muted); font-size: 12px; }
.note-navigation button:disabled { color: var(--muted); cursor: default; }
.note-navigation button[aria-current] { background: var(--soft); font-weight: 600; }
.note-navigation button:not(:disabled):hover { background: var(--hover); text-decoration: underline; text-underline-offset: 3px; }
@media (pointer: coarse) {
  .note-navigation button, .note-tag { min-height: 44px; }
}
@container notes (min-width: 950px) {
  .reader-tools { margin-left: auto; }
  .note-content { grid-template-columns: minmax(0, 1fr) minmax(168px, 25%); }
  .show-outline { display: none; }
  .note-navigation {
    position: sticky;
    top: 16px;
    max-height: calc(100dvh - 48px);
    overflow-y: auto;
    align-self: start;
    border-top: 0;
    border-left: 1px solid var(--line);
    padding: 4px 4px 4px 16px;
  }
}
</style>
