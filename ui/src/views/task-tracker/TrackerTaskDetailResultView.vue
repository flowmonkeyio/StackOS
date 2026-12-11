<script setup lang="ts">
import ArtifactRenderer from '@/components/renderers/ArtifactRenderer.vue'
import SourceDetailRenderer from '@/components/renderers/SourceDetailRenderer.vue'
import type { SchemaResourceOut } from '@/api'
import type { LibrarySource } from '@/lib/librarySources'

withDefaults(
  defineProps<{
    source: LibrarySource
    resource?: SchemaResourceOut | null
    schemaLoading?: boolean
    schemaError?: string | null
  }>(),
  {
    resource: null,
    schemaLoading: false,
    schemaError: null,
  },
)
</script>

<template>
  <div
    class="min-w-0 space-y-3"
    data-task-result-detail
  >
    <ArtifactRenderer
      v-if="source.source_kind === 'artifact'"
      :artifact="source.payload"
      embedded
    />
    <template v-else>
      <p
        v-if="schemaLoading"
        role="status"
        class="text-xs text-fg-muted"
      >
        Loading field descriptions…
      </p>
      <p
        v-if="schemaError"
        role="alert"
        class="text-xs text-warning-fg"
      >
        {{ schemaError }}. The saved source remains available in Details.
      </p>
      <SourceDetailRenderer
        :source="source"
        :resource="resource"
        reading
      />
    </template>
  </div>
</template>
