<script setup lang="ts">
import { computed } from 'vue'
import { UiBadge, UiCallout, UiDescriptionList, UiEmptyState } from '@/components/ui'
import { sanitizeForDisplay } from '@/lib/stackos/json'
import type {
  TaskExecutionContext,
  TaskExecutionContextArtifact,
  TaskExecutionContextArtifactPageInfo,
  TaskExecutionContextPageInfo,
} from './executionContextTypes'

const props = withDefaults(
  defineProps<{
    contexts?: TaskExecutionContext[]
    contextArtifacts?: Record<string, TaskExecutionContextArtifact[]>
    contextPageInfo?: TaskExecutionContextPageInfo | null
    contextArtifactPageInfo?: TaskExecutionContextArtifactPageInfo
    contextLoading?: boolean
    contextArtifactsLoading?: boolean
    contextError?: string | null
  }>(),
  {
    contexts: () => [],
    contextArtifacts: () => ({}),
    contextPageInfo: null,
    contextArtifactPageInfo: () => ({}),
    contextLoading: false,
    contextArtifactsLoading: false,
    contextError: null,
  },
)

const hiddenContextCount = computed(() => {
  const total = props.contextPageInfo?.totalEstimate ?? props.contexts.length
  return Math.max(0, total - props.contexts.length)
})

function hiddenArtifactCount(contextRef: string): number {
  const pageInfo = props.contextArtifactPageInfo[contextRef]
  const visible = (props.contextArtifacts[contextRef] ?? []).length
  const total = pageInfo?.totalEstimate ?? visible
  return Math.max(0, total - visible)
}

function contextScopeLabel(context: TaskExecutionContext): string {
  return [context.plugin_slug, context.provider_key].filter(Boolean).join(' / ') || 'generic'
}

function compactJson(value: Record<string, unknown> | undefined | null): string {
  if (!value || Object.keys(value).length === 0) return '-'
  return JSON.stringify(sanitizeForDisplay(value))
}

function artifactName(item: TaskExecutionContextArtifact): string {
  const name = item.artifact.name
  const uri = item.artifact.uri
  if (item.semantic_name) return item.semantic_name
  if (typeof name === 'string' && name) return name
  if (typeof uri === 'string' && uri) return uri
  return `Artifact #${item.artifact_id}`
}

function artifactDetail(item: TaskExecutionContextArtifact): string {
  const metadata = item.metadata_json ?? {}
  const artifact = item.artifact
  const bytes = metadata.bytes ?? artifact.size_bytes
  const contentType = metadata.content_type ?? artifact.mime_type
  return [contentType, bytes ? `${bytes} bytes` : null, item.action_ref].filter(Boolean).join(' · ')
}

function artifactPath(item: TaskExecutionContextArtifact): string {
  const metadataPath = item.metadata_json?.absolute_path
  if (typeof metadataPath === 'string' && metadataPath) return metadataPath
  const uri = item.artifact.uri
  return typeof uri === 'string' ? uri : ''
}
</script>

<template>
  <section class="space-y-3 border-t border-subtle pt-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h3 class="t-h3 text-fg-strong">
          Task context
        </h3>
        <p class="mt-0.5 text-sm text-fg-muted">
          Context refs and file-backed outputs linked directly to this task.
        </p>
      </div>
      <UiBadge>
        {{ contextPageInfo?.totalEstimate ?? contexts.length }} contexts
      </UiBadge>
    </div>

    <UiCallout
      v-if="contextError"
      tone="warning"
      density="compact"
    >
      {{ contextError }}
    </UiCallout>
    <p
      v-if="contextArtifactsLoading"
      class="text-xs text-fg-muted"
      role="status"
    >
      Loading file previews…
    </p>

    <p
      v-if="contextLoading"
      class="rounded-lg border border-dashed border-subtle bg-bg-surface-alt px-4 py-5 text-sm text-fg-muted"
    >
      Loading task contexts...
    </p>
    <UiEmptyState
      v-else-if="contexts.length === 0"
      title="No task contexts linked"
      description="Agents can link context_ref values to this task so credentials, provider scope, and files are easy to reuse."
      size="sm"
    />
    <div
      v-else
      class="grid gap-3"
    >
      <UiCallout
        v-if="hiddenContextCount > 0"
        tone="neutral"
        density="compact"
      >
        Showing first {{ contexts.length }} of {{ contextPageInfo?.totalEstimate }} contexts.
      </UiCallout>
      <article
        v-for="context in contexts"
        :key="context.context_ref"
        class="rounded-lg border border-subtle bg-bg-surface px-3 py-3"
      >
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0">
            <p class="truncate text-sm font-semibold text-fg-strong">
              {{ context.name }}
            </p>
            <p class="truncate font-mono text-xs text-fg-muted">
              {{ context.context_ref }}
            </p>
          </div>
          <span class="flex flex-wrap justify-end gap-1">
            <UiBadge tone="accent">{{ contextScopeLabel(context) }}</UiBadge>
            <UiBadge>{{ context.status }}</UiBadge>
          </span>
        </div>
        <p
          v-if="context.description"
          class="mt-2 text-sm text-fg-muted"
        >
          {{ context.description }}
        </p>
        <UiDescriptionList
          class="mt-3"
          layout="grid"
          :columns="2"
          density="compact"
          :items="[
            { label: 'Action', value: context.action_ref ?? '-', mono: true },
            { label: 'Credential', value: context.credential_ref ?? '-', mono: true },
            { label: 'Namespace', value: context.artifact_namespace ?? '-', mono: true },
            { label: 'Artifacts', value: context.artifact_count ?? 0 },
            { label: 'Output', value: compactJson(context.output_policy_json), mono: true },
            { label: 'Budget', value: compactJson(context.request_budget_json), mono: true },
          ]"
        />

        <div
          v-if="contextArtifacts[context.context_ref]?.length"
          class="mt-3 space-y-2 border-t border-subtle pt-3"
        >
          <p class="text-xs font-medium text-fg-muted">
            Files
          </p>
          <ul class="grid gap-2">
            <li
              v-for="artifact in contextArtifacts[context.context_ref] ?? []"
              :key="artifact.id"
              class="rounded-sm border border-subtle bg-bg-surface-alt px-3 py-2"
            >
              <div class="flex flex-wrap items-start justify-between gap-2">
                <div class="min-w-0">
                  <p class="truncate text-sm font-medium text-fg-strong">
                    {{ artifactName(artifact) }}
                  </p>
                  <p class="mt-1 text-xs text-fg-muted">
                    {{ artifactDetail(artifact) }}
                  </p>
                </div>
                <UiBadge v-if="artifact.action_call_id">
                  Call #{{ artifact.action_call_id }}
                </UiBadge>
              </div>
              <p
                v-if="artifactPath(artifact)"
                class="mt-1 truncate font-mono text-xs text-fg-muted"
              >
                {{ artifactPath(artifact) }}
              </p>
            </li>
          </ul>
          <p
            v-if="hiddenArtifactCount(context.context_ref) > 0"
            class="text-xs text-fg-muted"
          >
            Showing first {{ contextArtifacts[context.context_ref]?.length ?? 0 }} of
            {{ contextArtifactPageInfo[context.context_ref]?.totalEstimate }} files.
          </p>
        </div>
      </article>
    </div>
  </section>
</template>
