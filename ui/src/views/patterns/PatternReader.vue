<script setup lang="ts">
import { onMounted, ref, shallowRef } from 'vue'
import type { SchemaPatternDetail } from '@/api'
import MarkdownView from '@/components/MarkdownView.vue'
import { UiBadge, UiIcon } from '@/components/ui'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'

defineProps<{ entry: SchemaPatternDetail }>()
const emit = defineEmits<{ tag: [tag: string]; all: [] }>()
const article = ref<HTMLElement>()
const headings = shallowRef<HTMLElement[]>([])
// Use only headings that survived the shared Markdown renderer's sanitizer.
onMounted(() => {
  if (article.value) headings.value = Array.from(article.value.querySelectorAll<HTMLElement>('h1,h2,h3'))
    .filter(heading => heading.textContent?.trim())
})
function jump(heading: HTMLElement) {
  heading.tabIndex = -1
  heading.focus({ preventScroll: true })
  heading.scrollIntoView({ block: 'start' })
}
</script>

<template>
  <div class="reading-layout">
    <aside>
      <div class="grid gap-2 justify-items-start">
        <UiBadge :tone="entry.source === 'custom' ? 'info' : entry.source === 'customized' ? 'accent' : 'neutral'">
          {{ entry.source_label }}
        </UiBadge>
        <p class="text-fg-muted">
          Updated {{ formatAbsoluteDateTime(entry.updated_at) }}
        </p>
      </div>
      <div
        v-if="entry.tags.length"
        class="grid gap-2"
      >
        <h2>Tags <small class="text-fg-muted">{{ entry.tags.length }}</small></h2>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="tag in entry.tags.slice(0, 5)"
            :key="tag"
            class="focus-ring tag"
            type="button"
            :title="tag"
            :aria-label="`Filter by ${tag}`"
            @click="emit('tag', tag)"
          >
            <span class="truncate">{{ tag }}</span>
          </button>
          <button
            v-if="entry.tags.length > 5"
            class="focus-ring tag more"
            type="button"
            @click="emit('all')"
          >
            All {{ entry.tags.length }} tags <UiIcon
              name="chevron-right"
              class="size-3"
            />
          </button>
        </div>
      </div>
      <nav
        v-if="headings.length > 1"
        aria-label="Sections"
      >
        <h2>On this page</h2>
        <button
          v-for="(heading, index) in headings"
          :key="index"
          type="button"
          class="focus-ring"
          @click="jump(heading)"
        >
          {{ heading.textContent }}
        </button>
      </nav>
    </aside>
    <article
      ref="article"
      aria-label="Pattern guidance"
    >
      <MarkdownView :source="entry.body" />
    </article>
  </div>
</template>

<style scoped>
.reading-layout { display: grid; align-items: start; gap: var(--space); grid-template-columns: minmax(0,1fr) minmax(230px,26%); overflow-wrap: anywhere; }
aside, article { min-width: 0; border-radius: var(--radius); background: var(--panel); }
aside { grid-area: 1/2; display: grid; gap: var(--space); padding: var(--inset); position: sticky; top: var(--edge); max-height: calc(100dvh - 2 * var(--edge)); overflow-y: auto; font-size: 13px; }
h2 { font-size: 14px; font-weight: 570; }
small { margin-left: 4px; font-size: 13px; }
.tag { display: flex; align-items: center; gap: 5px; min-width: 0; max-width: 100%; padding: 5px 10px; font-weight: 470; border-radius: 20px; color: var(--muted); background: var(--soft); }
.tag.more { color: var(--accent); background: var(--accent-bg); }
.tag:hover { color: var(--text); background: var(--hover); }
nav { display: grid; gap: 4px; border-top: 1px solid var(--line); padding-top: var(--space); }
nav button { min-height: 28px; text-align: left; font-weight: 470; }
nav button:hover { color: var(--accent); }
article { padding: clamp(20px,3.4vw,54px); grid-area: 1/1; }
article :deep(.cs-markdown) { max-width: 76ch; margin-inline: auto; font-size: 15px; overflow-x: auto; }
article :deep(:is(h1,h2,h3)) { scroll-margin-top: var(--edge); }
@media (max-width: 740px) {
  .reading-layout { grid-template-columns: minmax(0,1fr); }
  aside, article { grid-area: auto; }
  aside { position: static; max-height: none; }
}
</style>
