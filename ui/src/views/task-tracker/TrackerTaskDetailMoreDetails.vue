<script setup lang="ts">
import { computed } from 'vue'
import { UiBadge, UiJsonBlock, UiMetadataStrip } from '@/components/ui'
import StatusBadge from '@/components/StatusBadge.vue'
import { formatDateTime, sanitizeForDisplay } from '@/lib/stackos/json'
import type { TrackerTask } from '@/lib/task-tracker/types'
import TaskPriorityBadge from './TaskPriorityBadge.vue'
import TrackerTaskDetailContextSection from './TrackerTaskDetailContextSection.vue'
import type {
  TaskExecutionContext,
  TaskExecutionContextArtifact,
  TaskExecutionContextArtifactPageInfo,
  TaskExecutionContextPageInfo,
} from './executionContextTypes'

const props = withDefaults(
  defineProps<{
    task: TrackerTask
    catalogueMode?: boolean
    serverDeliveryEnabled?: boolean
    contexts?: TaskExecutionContext[]
    contextArtifacts?: Record<string, TaskExecutionContextArtifact[]>
    contextPageInfo?: TaskExecutionContextPageInfo | null
    contextArtifactPageInfo?: TaskExecutionContextArtifactPageInfo
    contextLoading?: boolean
    contextArtifactsLoading?: boolean
    contextError?: string | null
  }>(),
  {
    catalogueMode: false,
    serverDeliveryEnabled: false,
    contexts: () => [],
    contextArtifacts: () => ({}),
    contextPageInfo: null,
    contextArtifactPageInfo: () => ({}),
    contextLoading: false,
    contextArtifactsLoading: false,
    contextError: null,
  },
)

const emit = defineEmits<{
  (e: 'contextDemand', open: boolean): void
}>()

const taskFacts = computed(() => [
  { label: 'Lane', value: props.task.lane_key, mono: true },
  { label: 'Type', value: props.task.task_type, mono: true },
  { label: 'Source', value: props.task.source_kind, mono: true },
  { label: 'Updated', value: formatDateTime(props.task.updated_at) },
])

const taskTraceFacts = computed(() => [
  { label: 'Created', value: formatDateTime(props.task.created_at) },
  { label: 'Completed', value: props.task.completed_at ? formatDateTime(props.task.completed_at) : '-' },
])

const workflowManaged = computed(
  () => props.task.source_kind === 'workflow' || typeof props.task.source_json?.run_plan_id === 'number',
)

function hasJsonObject(value: Record<string, unknown> | null): value is Record<string, unknown> {
  return Boolean(value && Object.keys(value).length > 0)
}

const rawJsonSections = computed(() =>
  [
    { label: 'Completion evidence', value: props.task.completion_evidence_json },
    { label: 'Source', value: props.task.source_json },
    { label: 'Context', value: props.task.context_json },
    { label: 'Metadata', value: props.task.metadata_json },
  ].filter((section): section is { label: string; value: Record<string, unknown> } =>
    hasJsonObject(section.value),
  ),
)

function onToggle(event: Event): void {
  if (!props.catalogueMode && !props.serverDeliveryEnabled) {
    emit('contextDemand', (event.target as HTMLDetailsElement).open)
  }
}
</script>

<template>
  <details
    class="border-t border-subtle pt-4"
    @toggle="onToggle"
  >
    <summary class="focus-ring cursor-pointer rounded-xs text-sm font-medium text-fg-muted">
      More details
    </summary>
    <div class="mt-4 space-y-5">
      <section class="space-y-3 rounded-lg border border-subtle bg-bg-surface-alt px-3 py-3">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0">
            <h3 class="t-h3 text-fg-strong">
              Overview
            </h3>
            <div class="mt-1.5 flex flex-wrap items-center gap-2">
              <StatusBadge
                domain="tracker"
                :status="task.status"
              />
              <TaskPriorityBadge :priority="task.priority_key" />
              <UiBadge
                v-if="workflowManaged"
                tone="accent"
              >
                Run plan linked
              </UiBadge>
            </div>
          </div>
        </div>
        <UiMetadataStrip
          :items="taskFacts"
          aria-label="Task core metadata"
        />
        <details class="rounded-sm border border-subtle bg-bg-surface px-2.5 py-1.5">
          <summary class="focus-ring cursor-pointer rounded-xs text-xs font-medium text-fg-muted">
            Trace
          </summary>
          <UiMetadataStrip
            class="mt-2"
            :items="taskTraceFacts"
            aria-label="Task trace metadata"
          />
        </details>
        <p class="text-xs text-fg-muted">
          Status is managed by the originating agent or run-plan lifecycle.
        </p>
      </section>

      <section
        v-if="task.goal"
        class="space-y-2"
      >
        <h3 class="t-h3 text-fg-strong">
          Goal
        </h3>
        <p class="max-w-[76ch] text-sm leading-6 text-fg-default">
          {{ task.goal }}
        </p>
      </section>

      <section
        v-if="task.definition_of_done_json.length"
        class="space-y-2 border-t border-subtle pt-4"
      >
        <h3 class="t-h3 text-fg-strong">
          Definition of done
        </h3>
        <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
          <li
            v-for="item in task.definition_of_done_json"
            :key="item"
            class="rounded-sm bg-bg-surface-alt px-2 py-1"
          >
            {{ item }}
          </li>
        </ul>
      </section>

      <section
        v-if="task.expected_outcomes_json.length || task.constraints_json.length"
        class="grid gap-4 border-t border-subtle pt-4 md:grid-cols-2"
      >
        <div
          v-if="task.expected_outcomes_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Expected outcomes
          </h3>
          <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
            <li
              v-for="item in task.expected_outcomes_json"
              :key="item"
              class="rounded-sm bg-bg-surface-alt px-2 py-1"
            >
              {{ item }}
            </li>
          </ul>
        </div>
        <div
          v-if="task.constraints_json.length"
          class="space-y-2"
        >
          <h3 class="t-h3 text-fg-strong">
            Constraints
          </h3>
          <ul class="grid gap-1.5 text-sm leading-5 text-fg-default">
            <li
              v-for="item in task.constraints_json"
              :key="item"
              class="rounded-sm bg-bg-surface-alt px-2 py-1"
            >
              {{ item }}
            </li>
          </ul>
        </div>
      </section>

      <TrackerTaskDetailContextSection
        v-if="!catalogueMode && !serverDeliveryEnabled"
        :contexts="contexts"
        :context-artifacts="contextArtifacts"
        :context-page-info="contextPageInfo"
        :context-artifact-page-info="contextArtifactPageInfo"
        :context-loading="contextLoading"
        :context-artifacts-loading="contextArtifactsLoading"
        :context-error="contextError"
      />

      <details
        v-if="rawJsonSections.length"
        class="rounded-lg border border-subtle bg-bg-surface px-3 py-2"
      >
        <summary class="focus-ring cursor-pointer rounded-xs text-xs font-medium text-fg-muted">
          Raw metadata
        </summary>
        <div class="mt-3 space-y-4">
          <div
            v-for="section in rawJsonSections"
            :key="section.label"
            class="space-y-2"
          >
            <p class="text-xs font-medium text-fg-muted">
              {{ section.label }}
            </p>
            <UiJsonBlock
              :data="sanitizeForDisplay(section.value)"
              density="compact"
              max-height="16rem"
              wrap
            />
          </div>
        </div>
      </details>
    </div>
  </details>
</template>
