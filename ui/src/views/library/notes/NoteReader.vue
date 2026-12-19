<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiButton, UiCallout, UiIcon } from '@/components/ui'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { noteMarkdown, splitProperties } from './viewModel'
import type { SchemaNoteDetail as NoteDetail, SchemaNoteLink as NoteLink, SchemaNoteLinks as NoteLinks } from '@/api'

const props = defineProps<{ projectId: number; note: NoteDetail; fragment: string }>()
const emit = defineEmits<{ navigate: [link: NoteLink]; denied: [] }>()
const links = ref<NoteLinks>()
const error = ref(false)
const loading = ref(false)
const pageSize = 50
const more = computed(() => links.value && (
  links.value.outgoing.length < links.value.outgoing_total ||
  links.value.backlinks.length < links.value.backlinks_total
))
const article = ref<HTMLElement>()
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
  }
}

function follow(ev: MouseEvent) {
  const index = (ev.target as HTMLElement).closest<HTMLElement>('[data-note-index]')?.dataset.noteIndex
  if (!index) return
  const link = links.value?.outgoing[Number(index)]
  if (link) emit('navigate', link)
}

function jump(heading: string, index?: number) {
  const headings = Array.from(article.value?.querySelectorAll<HTMLElement>('h1,h2,h3,h4,h5,h6') ?? [])
  const el = headings.find(node => node.textContent?.trim().toLowerCase() === heading.trim().toLowerCase())
    ?? headings[index ?? props.note.headings.indexOf(heading)]
  if (!el) return
  el.tabIndex = -1
  el.focus()
  el.scrollIntoView?.({ block: 'nearest' })
}

onBeforeUnmount(() => request.abort())
onMounted(async () => {
  if (!props.note.trashed) await load()
  await nextTick()
  if (props.fragment) jump(props.fragment)
})
</script>

<template>
  <div class="note-content">
    <article
      ref="article"
      class="min-w-0 space-y-3"
      @click="follow"
    >
      <div
        v-if="note.tags.length"
        class="flex flex-wrap gap-2"
      >
        <span
          v-for="tag in note.tags"
          :key="tag"
          class="rounded-full bg-bg-sunken px-2 py-1 text-xs text-fg-muted"
        >#{{ tag }}</span>
      </div>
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
      aria-label="Note navigation"
      class="note-navigation"
    >
      <section v-if="note.headings.length">
        <h3>Outline</h3>
        <button
          v-for="(heading, index) in note.headings"
          :key="index"
          type="button"
          @click="jump(heading, index)"
        >
          {{ heading }}
        </button>
      </section>
      <section v-if="links?.outgoing.length">
        <h3>Links</h3>
        <button
          v-for="(link, index) in links.outgoing"
          :key="index"
          type="button"
          :aria-label="link.create_path ? 'Create ' + link.target : undefined"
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
          :aria-label="'Backlink from ' + link.path"
          @click="emit('navigate', { ...link, fragment: '' })"
        >
          {{ link.path }}
          <small>{{ link.context }}</small>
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
  padding: 6px;
  width: 100%;
  border-radius: 6px;
  text-align: left;
  font-size: 13px;
  cursor: pointer;
}
.note-navigation small { display: block; color: var(--muted); font-size: 12px; }
.note-navigation button:hover { background: var(--hover); }
@container notes (min-width: 950px) {
  .note-content { grid-template-columns: minmax(0, 1fr) minmax(168px, 25%); }
  .note-navigation { border-top: 0; border-left: 1px solid var(--line); padding: 0 0 0 16px; }
}
</style>
