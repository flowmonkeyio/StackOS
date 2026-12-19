<script setup lang="ts">
// MarkdownView — sanitised markdown render with citation marker support.
//
// Render pipeline:
//   raw markdown
//   → marked() (sync mode, GFM tokenizers on, breaks off)
//   → citation markers like `[^1]` rewritten to <sup><a href="#cite-1">1</a></sup>
//   → DOMPurify.sanitize() (strips <script>, on-event handlers, etc.)

import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed } from 'vue'

interface Props {
  source: string
  /** Allow a restricted syntax renderer. Its output still passes through DOMPurify. */
  renderMarkdown?: (source: string) => string
  /** Show a one-line empty placeholder if `source` is empty/whitespace. */
  emptyMessage?: string
}

const props = withDefaults(defineProps<Props>(), {
  emptyMessage: 'Nothing to display.',
  renderMarkdown: undefined,
})

const CITATION_RE = /\[\^([\w-]+)\]/g

function rewriteCitations(html: string): string {
  return html.replace(CITATION_RE, (_match, id: string) => {
    const safeId = id.replace(/[^\w-]/g, '')
    return `<sup class="cs-citation"><a href="#cite-${safeId}" data-citation-id="${safeId}">${safeId}</a></sup>`
  })
}

const rendered = computed<string>(() => {
  const trimmed = props.source.trim()
  if (trimmed.length === 0) return ''
  // Leading spaces can mark a code block. Preserve them for the note resolver.
  const cited = props.renderMarkdown
    ? props.renderMarkdown(props.source)
    : rewriteCitations(marked.parse(trimmed, { async: false, gfm: true, breaks: false }))
  return DOMPurify.sanitize(cited, {
    USE_PROFILES: { html: true },
    ADD_ATTR: ['data-citation-id'],
  })
})
</script>

<template>
  <div
    v-if="rendered.length === 0"
    class="text-sm italic text-fg-muted"
  >
    {{ emptyMessage }}
  </div>
  <!-- eslint-disable vue/no-v-html — `rendered` runs through DOMPurify in the script. -->
  <div
    v-else
    class="cs-markdown max-w-none text-sm text-fg-default"
    v-html="rendered"
  />
</template>

<style scoped>
.cs-markdown :deep(h1) {
  font-size: 1.5rem;
  font-weight: 700;
  margin: 1.25rem 0 0.5rem;
}
.cs-markdown :deep(h2) {
  font-size: 1.25rem;
  font-weight: 600;
  margin: 1rem 0 0.4rem;
}
.cs-markdown :deep(h3) {
  font-size: 1.1rem;
  font-weight: 600;
  margin: 0.85rem 0 0.35rem;
}
.cs-markdown :deep(p) {
  margin: 0.5rem 0;
  line-height: 1.5;
}
.cs-markdown :deep(ul),
.cs-markdown :deep(ol) {
  padding-left: 1.5rem;
  margin: 0.5rem 0;
}
.cs-markdown :deep(li) {
  margin: 0.15rem 0;
}
.cs-markdown :deep(code) {
  font-family: var(--font-mono);
  background: var(--color-bg-sunken);
  border-radius: var(--radius-sm);
  padding: 0.05rem 0.3rem;
  font-size: 0.9em;
}
.cs-markdown :deep(pre) {
  background: var(--color-bg-sunken);
  border-radius: var(--radius-md);
  padding: 0.75rem;
  overflow-x: auto;
  margin: 0.75rem 0;
}
.cs-markdown :deep(pre code) {
  background: transparent;
  padding: 0;
}
.cs-markdown :deep(a) {
  color: var(--color-fg-link);
  text-decoration: underline;
  text-underline-offset: 2px;
}
.cs-markdown :deep(blockquote) {
  border-left: 3px solid var(--color-border-strong);
  padding-left: 0.75rem;
  margin: 0.5rem 0;
  color: var(--color-fg-muted);
}
.cs-markdown :deep(.cs-citation) {
  margin-left: 0.1rem;
}
</style>
