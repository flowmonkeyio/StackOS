<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import type { SchemaResourceOut } from '@/api'
import ArtifactRenderer from '@/components/renderers/ArtifactRenderer.vue'
import SourceDetailRenderer from '@/components/renderers/SourceDetailRenderer.vue'
import { UiButton, UiCallout, UiDescriptionList, UiIcon, UiIconButton, UiLoadingState, UiSegmentedControl, UiSidePanel } from '@/components/ui'
import type { LibrarySource } from '@/lib/librarySources'
import { formatDateTime } from '@/lib/stackos/json'
import { humanLabel, pageStatus, sourceUpdated, type LibraryReader } from './viewModel'

const props = defineProps<{
  rows: LibrarySource[]
  identity: string
  schema?: SchemaResourceOut
  typeLabel: string
  schemaError?: string | null
  schemaLoaded: boolean
  reader?: LibraryReader
  routeDialog: boolean
}>()
const emit = defineEmits<{ inspect: [item: string]; retry: []; schema: [] }>()
const panel = ref<InstanceType<typeof UiSidePanel>>()
const artifact = ref<InstanceType<typeof ArtifactRenderer>>()
const index = computed(() => props.rows.findIndex(row => row.identity === props.identity))
const source = computed(() => props.rows[index.value])
const replacement = computed(() => source.value?.source_kind === 'artifact' ? source.value.payload.superseded_by_artifact_id : null)
const page = computed(() => props.reader?.page)
const raw = ref(false)
const kind = computed(() => source.value?.source_kind === 'artifact' ? 'File' : 'Overview')
const stamp = computed(() => source.value && sourceUpdated(source.value))
const updated = computed(() => stamp.value ? formatDateTime(stamp.value) : '—')
const description = computed(() => {
  const item = source.value
  if (!item) return undefined
  const origin = item.plugin_slug ? humanLabel(item.plugin_slug) : 'Project'
  return `${origin} · ${props.typeLabel} #${item.source_id}`
})
function mode(value: string | number) {
  raw.value = value === 'source'
  if (panel.value?.body) panel.value.body.scrollTop = 0
}
function stepBack() {
  if (!source.value || !(raw.value || artifact.value?.previewing)) return false
  artifact.value?.closePreview()
  mode('overview')
  return true
}
function dismiss() {
  stepBack()
  emit('inspect', '')
}
defineExpose({ stepBack })
function move(delta: number) {
  const row = props.rows[index.value + delta]
  if (!row) return
  mode('overview')
  emit('inspect', row.identity)
  void nextTick(() => panel.value?.body?.closest('aside')?.focus({ preventScroll: true }))
}
</script>

<template>
  <UiSidePanel
    ref="panel"
    :model-value="Boolean(identity)"
    :route-dialog="routeDialog"
    :title="source?.title ?? (page?.loading ? 'Loading selected content…' : 'Selected content unavailable')"
    :description="description"
    :back="source && (raw || artifact?.previewing) ? stepBack : undefined"
    @close="dismiss"
  >
    <div
      aria-label="Selected saved content"
      role="region"
      class="library-reader"
    >
      <UiCallout
        v-if="page?.error"
        tone="warning"
      >
        {{ pageStatus(page) }}. {{ page.error }}
        <UiButton
          size="sm"
          :loading="page.loading"
          @click="emit('retry')"
        >
          Retry {{ reader?.label }}
        </UiButton>
      </UiCallout>
      <UiLoadingState
        v-if="page?.loading"
        :inline="!!source"
        :label="source ? 'Refreshing selected content…' : 'Reading saved sources'"
        shape="detail"
      />
      <template v-if="source">
        <div class="flex items-center justify-between gap-2 flex-wrap text-sm text-fg-muted">
          <UiSegmentedControl
            label="Reading view"
            :model-value="raw ? 'source' : 'overview'"
            :options="[{ key: 'overview', label: kind }, { key: 'source', label: 'Source data' }]"
            @update:model-value="mode"
          />
          <span>{{ kind === 'File' ? 'Added' : 'Updated' }} {{ updated }}</span>
        </div>
        <UiCallout
          v-if="source.source_kind === 'resource_record' && schemaError"
          tone="warning"
        >
          {{ schemaLoaded ? 'Showing last accepted labels and fields.' : 'Field descriptions unavailable. Inspect the saved source data.' }}
          <UiButton
            size="sm"
            @click="emit('schema')"
          >
            Retry descriptions
          </UiButton>
        </UiCallout>
        <SourceDetailRenderer
          v-if="raw"
          :source="source"
          mode="source"
        />
        <template v-else>
          <template v-if="source.source_kind === 'artifact'">
            <ArtifactRenderer
              ref="artifact"
              :key="source.identity"
              :artifact="source.payload"
              embedded
              in-reader
            />
            <RouterLink
              v-if="source.plugin_slug === 'finance'"
              class="focus-ring rounded-sm font-medium"
              :to="`/projects/${source.project_id}/finance`"
            >Open Finance</RouterLink>
            <UiButton
              v-if="replacement"
              variant="link"
              :disabled="!rows.some(item => item.identity === 'artifact:' + replacement)"
              @click="emit('inspect', 'artifact:' + replacement)"
            >
              Replaced by file #{{ replacement }}
            </UiButton>
          </template>
          <SourceDetailRenderer
            v-else
            :key="source.identity"
            :source="source"
            :resource="schema"
            mode="overview"
            reading
          />
          <details
            :key="'metadata:' + source.identity"
            class="border-t border-subtle pt-3"
          >
            <summary class="focus-ring cursor-pointer rounded-sm py-1 font-medium">
              Record details
            </summary>
            <UiDescriptionList
              class="mt-2"
              :items="[
                { label: 'Project', value: '#' + source.project_id },
                { label: 'Source', value: source.plugin_slug ? humanLabel(source.plugin_slug) : 'Project' },
                { label: 'Identity', value: source.identity },
                { label: 'Type', value: typeLabel },
              ]"
            />
          </details>
        </template>
      </template>
      <template v-else-if="!page?.loading">
        <p>This item is outside the loaded list or current filters. Load more items or clear the selection.</p>
        <UiButton @click="dismiss">
          Return to the list
        </UiButton>
      </template>
    </div>
    <template #footer>
      <div
        v-if="source"
        class="mr-auto flex items-center gap-2 text-sm text-fg-muted tabular-nums"
      >
        <UiIconButton
          aria-label="Previous item"
          :disabled="index === 0"
          @click="move(-1)"
        >
          <UiIcon name="chevron-left" />
        </UiIconButton>
        <span role="status">{{ index + 1 }} / {{ rows.length }}</span>
        <UiIconButton
          aria-label="Next item"
          :disabled="index === rows.length - 1"
          @click="move(1)"
        >
          <UiIcon name="chevron-right" />
        </UiIconButton>
      </div>
      <UiButton
        variant="ghost"
        aria-label="Close details"
        @click="dismiss"
      >
        Close
      </UiButton>
    </template>
  </UiSidePanel>
</template>

<style scoped>
.library-reader { min-width: 0; overflow-wrap: anywhere; display: grid; gap: var(--space); line-height: 1.6; }
.library-reader > * { min-width: 0; }
.library-reader :deep(.ui-description-list__item) { overflow-wrap: anywhere; }
@media (max-width: 440px) {
  .library-reader :deep(.ui-description-list__item) { grid-template-columns: minmax(0, 1fr); gap: 4px; }
}
</style>
