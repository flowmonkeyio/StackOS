<script setup lang="ts">
import { computed, nextTick, onBeforeUpdate, reactive, ref, toRef } from 'vue'
import TrackerTicketRail from './TrackerTicketRail.vue'
import TaskPriorityBadge from './TaskPriorityBadge.vue'

import {
  UiBadge,
  UiButton,
  UiCallout,
  UiConfirmDialog,
  UiDialog,
  UiDescriptionList,
  UiEmptyState,
  UiJsonBlock,
  UiMetadataStrip,
  UiLoadingState,
  UiFormField,
  UiSectionHeader,
  UiSegmentedControl,
  UiTextarea,
} from '@/components/ui'
import MarkdownView from '@/components/MarkdownView.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AgentUsageSummary from '@/components/domain/AgentUsageSummary.vue'
import ActiveExecutionLine from '@/components/domain/ActiveExecutionLine.vue'
import TaskDeliveryStop from '@/components/domain/TaskDeliveryStop.vue'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { taskRunAbortTarget } from '@/composables/useRunAbort'
import { formatDateTime, sanitizeForDisplay } from '@/lib/stackos/json'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { deliveryControlStatus, isAutomaticDeliveryTask, taskDeliveryState } from '@/lib/task-tracker/delivery'
import type { DropdownItem } from '@/components/ui/UiDropdownMenu.vue'
import { currentTaskTicket, isOpenTicket, taskResultSource } from './viewModel'
import { useTrackerTaskContent } from './useTrackerTaskContent'
import TrackerTicketDetailContent from './TrackerTicketDetailContent.vue'
import TrackerTaskResults from './TrackerTaskResults.vue'
import TrackerTaskHistory from './TrackerTaskHistory.vue'
import SourceDetailRenderer from '@/components/renderers/SourceDetailRenderer.vue'
import ArtifactRenderer from '@/components/renderers/ArtifactRenderer.vue'
import type { SchemaResourceOut, SchemaTaskActivityItem, SchemaTaskResultItem } from '@/api'
import type { LibrarySource } from '@/lib/librarySources'
import type { TaskInspectionPageState } from './useTaskInspectionPage'

import type {
  TaskExecutionContext,
  TaskExecutionContextArtifact,
  TaskExecutionContextArtifactPageInfo,
  TaskExecutionContextPageInfo,
} from './executionContextTypes'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    task: TrackerTask | null
    deliveryActions?: DropdownItem[]
    tickets?: TrackerTicket[]
    loading?: boolean
    error?: string | null
    ticketKey?: string
    ticket?: TrackerTicket | null
    ticketError?: string | null
    canGoBack?: boolean
    refreshContent?: ((taskKey: string) => Promise<TrackerTask>) | null
    contexts?: TaskExecutionContext[]
    contextArtifacts?: Record<string, TaskExecutionContextArtifact[]>
    contextPageInfo?: TaskExecutionContextPageInfo | null
    contextArtifactPageInfo?: TaskExecutionContextArtifactPageInfo
    contextLoading?: boolean
    contextArtifactsLoading?: boolean
    contextError?: string | null
    activity?: TaskInspectionPageState<SchemaTaskActivityItem>
    results?: TaskInspectionPageState<SchemaTaskResultItem>
    resultResources?: SchemaResourceOut[]
    resultSchemaLoading?: boolean
    resultSchemaError?: string | null
  }>(),
  {
    contexts: () => [],
    deliveryActions: () => [],
    tickets: () => [],
    loading: false,
    error: null,
    ticketKey: '',
    ticket: null,
    ticketError: null,
    canGoBack: true,
    refreshContent: null,
    contextArtifacts: () => ({}),
    contextPageInfo: null,
    contextArtifactPageInfo: () => ({}),
    contextLoading: false,
    contextArtifactsLoading: false,
    contextError: null,
    activity: undefined,
    results: undefined,
    resultResources: () => [],
    resultSchemaError: null,
    resultSchemaLoading: false,
  },
)

const emit = defineEmits<{
  (e: 'contextDemand', open: boolean): void
  (e: 'update:modelValue', value: boolean): void
  (e: 'viewDependencies', taskKey: string): void
  (e: 'openTicket', ticket: TrackerTicket): void
  (e: 'retry'): void
  (e: 'backToTask'): void
  (e: 'moreResults'): void
  (e: 'retryResults'): void
  (e: 'moreHistory'): void
  (e: 'retryHistory'): void
  (e: 'inspectResult', source: LibrarySource): void
}>()

const content = reactive(useTrackerTaskContent({
  task: toRef(props, 'task'),
  refresh: async (taskKey) => {
    if (!props.refreshContent) throw new Error('Content editing is unavailable.')
    return props.refreshContent(taskKey)
  },
}))
const frame = ref<{ body: HTMLElement | null; focusTitle: () => void } | null>(null)
const taskPane = ref<HTMLElement | null>(null)
const rail = ref<InstanceType<typeof TrackerTicketRail>>()
const sections = ['Details', 'Results', 'History', 'Context'].map(label => ({ key: label, label }))
const section = ref('Details')
function showSection(value: string | number) {
  section.value = String(value)
  emit('contextDemand', value === 'Context')
  if (frame.value?.body) frame.value.body.scrollTop = 0
}
const feedback = ref<HTMLElement | null>(null)
const resultIdentity = ref('')
const selectedResult = computed(() => {
  if (!resultIdentity.value) return null
  const item = props.results?.items.find(row => `${row.source_kind}:${row.source_id}` === resultIdentity.value)
  return item ? taskResultSource(item) : null
})
const resultResource = computed(() => {
  const source = selectedResult.value
  return source?.source_kind === 'resource_record'
    ? props.resultResources.find(resource => resource.id === source.payload.resource_id) ?? null : null
})
let taskScroll = 0
let returnFocus: HTMLElement | null = null
let currentTaskKey = props.task ? `${props.task.project_id}:${props.task.key}` : ''
let renderedTask = props.task

function syncTask(task: TrackerTask | null): void {
  renderedTask = task
  const identity = task ? `${task.project_id}:${task.key}` : ''
  if (identity !== currentTaskKey) {
    currentTaskKey = identity
    section.value = 'Details'
    resultIdentity.value = ''
    taskScroll = 0
    returnFocus = null
    if (frame.value?.body) frame.value.body.scrollTop = 0
  }
  content.syncTask(task)
}
onBeforeUpdate(() => {
  if (props.task !== renderedTask) syncTask(props.task)
  if (resultIdentity.value && !selectedResult.value) {
    resultIdentity.value = ''
    void nextTick(() => frame.value?.focusTitle())
  }
})

function prepareInspection(nextTicketKey: string): void {
  if (!props.ticketKey && nextTicketKey) {
    taskScroll = frame.value?.body?.scrollTop ?? 0
    rail.value?.remember()
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
}

async function openResult(source: LibrarySource): Promise<void> {
  taskScroll = frame.value?.body?.scrollTop ?? 0
  returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  rail.value?.remember()
  resultIdentity.value = source.identity
  await nextTick()
  if (frame.value?.body) frame.value.body.scrollTop = 0
  frame.value?.focusTitle()
}

async function closeResult(): Promise<void> {
  resultIdentity.value = ''
  await returnToTask()
}

async function enterTicket(): Promise<void> {
  // Let the dialog's initial focus lifecycle finish before focusing this inspection.
  await nextTick()
  await nextTick()
  if (!props.modelValue || !props.ticketKey) return
  rail.value?.reveal()
  if (frame.value?.body) frame.value.body.scrollTop = 0
  frame.value?.focusTitle()
}

async function returnToTask(): Promise<void> {
  await nextTick()
  if (!props.modelValue || props.ticketKey) return
  if (frame.value?.body) frame.value.body.scrollTop = taskScroll
  rail.value?.restore()
  const opener = returnFocus?.isConnected ? returnFocus
    : frame.value?.body?.closest('[role="dialog"]')?.querySelector<HTMLElement>('[data-current-ticket]')
  if (opener) opener.focus({ preventScroll: true })
  else frame.value?.focusTitle()
}

async function beginEdit(): Promise<void> {
  content.beginEdit()
  await nextTick()
  taskPane.value?.querySelector<HTMLTextAreaElement>('[data-description-editor]')?.focus()
}

async function cancelEdit(): Promise<void> {
  await content.cancelEdit()
  await nextTick()
  if (!content.editing) taskPane.value?.querySelector<HTMLElement>('[data-edit-content]')?.focus({ preventScroll: true })
}

const saveLabel = computed(() => {
  if (content.pendingIntent && !content.saving) return 'Retry save'
  const hasDescription = content.pendingIntent ? Object.hasOwn(content.pendingIntent, 'description') : content.descriptionChanged
  const hasInput = content.pendingIntent ? Boolean(content.pendingIntent.additional_input) : Boolean(content.additionalInput.trim())
  if (hasDescription && hasInput) return 'Save description and input'
  return hasDescription ? 'Save description' : 'Add input'
})
const feedbackMessage = computed(() => content.saving ? content.error || 'Saving…'
  : content.refreshing ? 'Loading latest content…' : content.error || content.notice)

async function runContentAction(action: () => Promise<void>): Promise<void> {
  const task = props.task
  if (!task) return
  const focusFeedback = () => {
    if (props.modelValue && !props.ticketKey && props.task?.key === task.key && props.task.project_id === task.project_id) {
      feedback.value?.focus({ preventScroll: true })
    }
  }
  const request = action()
  await nextTick()
  focusFeedback()
  await request
  await nextTick()
  focusFeedback()
}

function dismiss() {
  if (selectedResult.value) void closeResult()
  else if (props.ticketKey && props.canGoBack) emit('backToTask')
  else emit('update:modelValue', false)
}

function confirmLeave() {
  if (selectedResult.value && !content.discard) {
    void closeResult()
    return false
  }
  return content.confirmLeave()
}

defineExpose({ confirmLeave, syncTask, prepareInspection, focusTitle: () => frame.value?.focusTitle() })

const operatorInputs = computed(() => {
  const items = props.task?.context_json?.operator_inputs
  if (!Array.isArray(items)) return []
  return items.filter((item): item is { id: string; text: string; created_at: string; actor: string } =>
    item && typeof item === 'object' && typeof item.id === 'string'
    && typeof item.text === 'string' && typeof item.created_at === 'string',
  )
})
const followups = computed(() => {
  const items = props.task?.context_json?.followups
  if (!Array.isArray(items)) return []
  return items.filter((item): item is { text: string; source_ticket_key: string; source_attempt: number; created_at: string } =>
    item && typeof item === 'object' && typeof item.text === 'string' && item.text.trim().length > 0
    && typeof item.source_ticket_key === 'string' && item.source_ticket_key.length > 0
    && Number.isInteger(item.source_attempt) && item.source_attempt > 0 && typeof item.created_at === 'string',
  ).map((item) => ({ ...item, ticket: props.tickets.find((ticket) => ticket.key === item.source_ticket_key) }))
})
const completedCount = computed(() => props.tickets.filter((ticket) => ticket.status === 'complete').length)

const busy = computed(() => content.saving || content.refreshing)
const showSave = computed(() => props.refreshContent && (content.editing || content.dirty || content.pendingIntent || busy.value))
const stoppedKey = computed(() => {
  const delivery = taskDeliveryState(props.task)
  return delivery?.status === 'stopped' ? delivery.ticketKey : null
})
const current = computed(() => currentTaskTicket(props.task, props.tickets))
const deliveryItems = computed(() => props.error ? [] : props.deliveryActions)
const currentLabel = computed(() => {
  const row = current.value
  if (!row) return ''
  if (stoppedKey.value === row.key) return 'Stopped ticket'
  if (row.status === 'in-progress') return 'Current ticket'
  return isOpenTicket(row) ? 'Next ticket' : 'Last ticket'
})
const position = computed(() => props.tickets.findIndex(row => row.key === props.ticketKey))
function stepTicket(delta: number) {
  const row = props.tickets[position.value + delta]
  if (row && position.value >= 0 && !busy.value) emit('openTicket', row)
}
const description = computed(() => {
  const { task, ticket, ticketKey } = props
  if (ticketKey) return ticket && task ? `Ticket #${ticket.id} · Task #${task.id} · ${ticketKey}` : ticketKey
  return task ? `Task #${task.id} · ${task.key}` : undefined
})

const taskFacts = computed(() => {
  const task = props.task
  if (!task) return []
  return [
    { label: 'Lane', value: task.lane_key, mono: true },
    { label: 'Type', value: task.task_type, mono: true },
    { label: 'Source', value: task.source_kind, mono: true },
    { label: 'Updated', value: formatDateTime(task.updated_at) },
  ]
})

const taskTraceFacts = computed(() => {
  const task = props.task
  if (!task) return []
  return [
    { label: 'Created', value: formatDateTime(task.created_at) },
    { label: 'Completed', value: task.completed_at ? formatDateTime(task.completed_at) : '-' },
  ]
})

const workflowManaged = computed(() => {
  const task = props.task
  if (!task) return false
  return task.source_kind === 'workflow' || typeof task.source_json?.run_plan_id === 'number'
})

const hasTaskJson = computed(() => {
  const task = props.task
  if (!task) return false
  return [
    task.completion_evidence_json,
    task.source_json,
    task.context_json,
    task.metadata_json,
  ].some(hasJsonObject)
})

function hasJsonObject(value: Record<string, unknown> | null): boolean {
  return Boolean(value && Object.keys(value).length > 0)
}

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
  const artifactName = item.artifact.name
  const artifactUri = item.artifact.uri
  if (item.semantic_name) return item.semantic_name
  if (typeof artifactName === 'string' && artifactName) return artifactName
  if (typeof artifactUri === 'string' && artifactUri) return artifactUri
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
  <UiDialog
    ref="frame"
    route-dialog
    :model-value="modelValue"
    :title="ticketKey ? ticket?.title ?? 'Ticket details' : selectedResult?.title ?? task?.title ?? 'Task detail'"
    :description="description"
    size="xl"
    layout="detail"
    scroll-body
    @update:model-value="!$event && dismiss()"
  >
    <div
      class="work-inspection"
      :class="{ 'work-inspection--split': task && !selectedResult }"
    >
      <div class="work-inspection__reading">
        <UiLoadingState
          v-if="loading && task && !ticketKey"
          inline
          label="Updating task details…"
        />
        <div
          :key="task?.key ?? 'loading'"
          ref="taskPane"
          :hidden="Boolean(ticketKey || selectedResult)"
          :inert="ticketKey || selectedResult ? true : undefined"
          class="tracker-task-detail min-w-0"
        >
          <UiLoadingState
            v-if="loading && !task"
            label="Loading task details…"
          />
          <UiCallout
            v-if="error"
            tone="danger"
          >
            {{ error }}
            <UiButton
              variant="ghost"
              size="sm"
              :disabled="loading"
              @click="$emit('retry')"
            >
              Retry
            </UiButton>
          </UiCallout>
          <div
            v-if="task"
            class="space-y-5"
          >
            <UiSegmentedControl
              :model-value="section"
              :options="sections"
              label="Task sections"
              @select="showSection"
            />
            <div class="task-state flex flex-wrap items-center gap-2 text-sm text-fg-muted">
              <StatusBadge
                :domain="taskDeliveryState(task)?.status === 'stopped' ? 'delivery' : 'tracker'"
                :status="taskDeliveryState(task)?.status === 'stopped' ? 'stopped' : task.status"
              />
              <span v-if="error && isAutomaticDeliveryTask(task)">Delivery status unavailable</span>
              <StatusBadge
                v-else-if="deliveryControlStatus(task.status, task.delivery)"
                domain="delivery"
                :status="task.delivery!.status"
              />
              <UiBadge
                v-else-if="isAutomaticDeliveryTask(task)"
                tone="info"
              >
                Automated
              </UiBadge>
              <span v-else>Manual</span>
              <TaskPriorityBadge :priority="task.priority_key" />
              <!-- With no execution, ActiveExecutionLine already shows the owner as the assignment. -->
              <span
                v-if="task.active_execution || task.agent_stats?.last_execution || !task.owner"
                aria-label="Task owner"
              >Owner <span class="text-fg-default">{{ task.owner ?? 'Unassigned' }}</span></span>
            </div>
            <div
              v-show="section === 'Details'"
              class="task-overview flex flex-col gap-5"
            >
              <AgentUsageSummary
                v-if="isAutomaticDeliveryTask(task)"
                :metrics="task.agent_stats"
                :active="!!task.active_execution"
                compact
                aria-label="Task total usage"
                title="Task total usage"
              />
              <ActiveExecutionLine
                v-if="task.active_execution || task.agent_stats?.last_execution || task.owner || task.work_duration?.total_seconds != null"
                :item="task"
                :execution="task.active_execution"
                :last-execution="task.agent_stats?.last_execution"
                :owner="task.owner"
                detailed
                focusable
              />
              <UiCallout
                v-if="taskDeliveryState(task)?.status === 'stopped'"
                tone="warning"
                density="compact"
              >
                <details class="text-sm">
                  <summary class="focus-ring flex cursor-pointer items-center gap-3 rounded-xs">
                    <span class="min-w-0 flex-1 line-clamp-2 break-words text-fg-default">{{ taskDeliveryState(task)?.reason || 'No reason was recorded.' }}</span>
                    <span class="shrink-0 text-fg-link">View details</span>
                  </summary>
                  <TaskDeliveryStop
                    class="mt-3"
                    :delivery="taskDeliveryState(task)"
                    :tickets="tickets"
                    detailed
                  />
                  <UiButton
                    v-if="tickets.find(row => row.key === taskDeliveryState(task)?.ticketKey)"
                    size="sm"
                    variant="ghost"
                    @click="$emit('openTicket', tickets.find(row => row.key === taskDeliveryState(task)?.ticketKey)!)"
                  >
                    View ticket
                  </UiButton>
                </details>
              </UiCallout>
              <UiCallout
                v-else-if="!error && deliveryControlStatus(task.status, task.delivery)"
                :tone="task.delivery?.status === 'pausing' ? 'warning' : 'info'"
                density="compact"
              >
                <span v-if="task.delivery?.status === 'pausing'">Automated work may still be running. Wait for the worker to exit, then retry from Task actions.</span>
                <span v-else-if="task.delivery?.status === 'manual'">Continue in your terminal. Use Task actions to resume automated delivery when you’re finished.</span>
                <span v-else>Use Task actions to take over in your terminal or resume automated delivery.</span>
                <p
                  v-if="taskDeliveryState(task)?.reason"
                  class="break-words"
                >
                  {{ taskDeliveryState(task)?.reason }}
                </p>
              </UiCallout>
              <section class="space-y-2 border-t border-subtle pt-4">
                <div class="flex items-center justify-between gap-3">
                  <h3 class="t-h3 text-fg-strong">
                    Description
                  </h3>
                  <UiButton
                    v-if="refreshContent && !content.editing"
                    variant="secondary"
                    size="sm"
                    icon-left="edit"
                    data-edit-content
                    :disabled="content.locked"
                    @click="beginEdit"
                  >
                    Edit description
                  </UiButton>
                  <UiButton
                    v-else-if="content.editing"
                    variant="ghost"
                    size="sm"
                    :disabled="content.locked"
                    @click="cancelEdit"
                  >
                    Cancel edit
                  </UiButton>
                </div>
                <UiFormField
                  v-if="content.editing"
                  label="Description"
                  hide-label
                  :dirty="content.description !== task.description"
                >
                  <UiTextarea
                    v-model="content.description"
                    data-description-editor
                    resize="none"
                    :rows="4"
                    :maxlength="20000"
                    :readonly="content.locked"
                  />
                </UiFormField>
                <p
                  v-else
                  class="whitespace-pre-wrap break-words text-sm leading-5 text-fg-default"
                >
                  {{ task.description || 'No description yet.' }}
                </p>
                <UiCallout
                  v-if="content.latestDescription !== null"
                  tone="neutral"
                  density="compact"
                >
                  <p class="font-medium">
                    Latest saved description
                  </p>
                  <p class="mt-1 whitespace-pre-wrap break-words">
                    {{ content.latestDescription || 'No description.' }}
                  </p>
                </UiCallout>
              </section>
              <section
                v-if="refreshContent || operatorInputs.length"
                class="space-y-3 border-t border-subtle pt-4"
              >
                <h3 class="t-h3 text-fg-strong">
                  Additional input
                </h3>
                <ol
                  v-if="operatorInputs.length"
                  class="space-y-3"
                  aria-label="Additional input history"
                >
                  <li
                    v-for="input in operatorInputs"
                    :key="input.id"
                    class="rounded-lg border border-subtle bg-bg-surface-alt px-3 py-2"
                  >
                    <p class="text-xs text-fg-muted">
                      Operator · {{ formatDateTime(input.created_at) }}
                    </p>
                    <p class="mt-1 whitespace-pre-wrap break-words text-sm leading-5 text-fg-default">
                      {{ input.text }}
                    </p>
                  </li>
                </ol>
                <UiFormField
                  v-if="refreshContent"
                  label="Add context"
                >
                  <UiTextarea
                    v-model="content.additionalInput"
                    resize="none"
                    :rows="3"
                    :maxlength="20000"
                    :readonly="content.locked"
                    placeholder="Write a clarification or add a link…"
                  />
                </UiFormField>
              </section>
              <section
                v-if="followups.length"
                class="space-y-3 border-t border-subtle pt-4"
              >
                <UiSectionHeader
                  as="h3"
                  title="Followups"
                  description="Notes outside current work. They do not block completion or start new work."
                />
                <ol
                  class="space-y-3"
                  aria-label="Task followups"
                >
                  <li
                    v-for="(note, index) in followups"
                    :key="index"
                    class="min-w-0 rounded-lg border border-subtle bg-bg-surface-alt px-3 py-2"
                  >
                    <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
                      <UiButton
                        v-if="note.ticket"
                        variant="ghost"
                        size="sm"
                        class="max-w-full font-mono"
                        @click="$emit('openTicket', note.ticket)"
                      >
                        <span class="truncate">{{ note.source_ticket_key }}</span>
                      </UiButton>
                      <span
                        v-else
                        class="min-w-0 break-words"
                      >
                        <span class="font-mono">{{ note.source_ticket_key }}</span> · Source ticket unavailable
                      </span>
                      <span>Attempt {{ note.source_attempt }}</span>
                      <time :datetime="note.created_at">{{ formatDateTime(note.created_at) }}</time>
                    </div>
                    <MarkdownView
                      class="mt-1 break-words [overflow-wrap:anywhere]"
                      :source="note.text"
                    />
                  </li>
                </ol>
              </section>
              <details
                class="border-t border-subtle pt-4"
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

                  <details
                    v-if="hasTaskJson"
                    class="rounded-lg border border-subtle bg-bg-surface px-3 py-2"
                  >
                    <summary class="focus-ring cursor-pointer rounded-xs text-xs font-medium text-fg-muted">
                      Raw metadata
                    </summary>
                    <div class="mt-3 space-y-4">
                      <div
                        v-if="hasJsonObject(task.completion_evidence_json)"
                        class="space-y-2"
                      >
                        <p class="text-xs font-medium text-fg-muted">
                          Completion evidence
                        </p>
                        <UiJsonBlock
                          :data="sanitizeForDisplay(task.completion_evidence_json)"
                          density="compact"
                          max-height="16rem"
                          wrap
                        />
                      </div>
                      <div
                        v-if="hasJsonObject(task.source_json)"
                        class="space-y-2"
                      >
                        <p class="text-xs font-medium text-fg-muted">
                          Source
                        </p>
                        <UiJsonBlock
                          :data="sanitizeForDisplay(task.source_json)"
                          density="compact"
                          max-height="16rem"
                          wrap
                        />
                      </div>
                      <div
                        v-if="hasJsonObject(task.context_json)"
                        class="space-y-2"
                      >
                        <p class="text-xs font-medium text-fg-muted">
                          Context
                        </p>
                        <UiJsonBlock
                          :data="sanitizeForDisplay(task.context_json)"
                          density="compact"
                          max-height="16rem"
                          wrap
                        />
                      </div>
                      <div
                        v-if="hasJsonObject(task.metadata_json)"
                        class="space-y-2"
                      >
                        <p class="text-xs font-medium text-fg-muted">
                          Metadata
                        </p>
                        <UiJsonBlock
                          :data="sanitizeForDisplay(task.metadata_json)"
                          density="compact"
                          max-height="16rem"
                          wrap
                        />
                      </div>
                    </div>
                  </details>
                </div>
              </details>
            </div>
            <TrackerTaskResults
              v-show="section === 'Results'"
              :state="results"
              @open="openResult($event); $emit('inspectResult', $event)"
              @more="$emit('moreResults')"
              @retry="$emit('retryResults')"
            />
            <TrackerTaskHistory
              v-show="section === 'History'"
              :key="`${task.project_id}:${task.key}`"
              :state="activity"
              @more="$emit('moreHistory')"
              @retry="$emit('retryHistory')"
            />
            <section
              v-show="section === 'Context'"
              class="space-y-3 border-t border-subtle pt-4"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 class="t-h3 text-fg-strong">
                    Task context
                  </h3>
                  <p class="mt-0.5 text-sm text-fg-muted">
                    Context refs and file-backed outputs linked directly to this task.
                  </p>
                </div>
                <UiBadge v-if="contextPageInfo || contexts.length || (!contextLoading && !contextError)">
                  {{ contextPageInfo?.totalEstimate ?? contexts.length }} contexts
                </UiBadge>
              </div>

              <UiCallout
                v-if="contextError"
                tone="warning"
                density="compact"
              >
                {{ contextError }}
                <UiButton
                  size="sm"
                  :loading="contextLoading"
                  @click="$emit('contextDemand', true)"
                >
                  Retry contexts
                </UiButton>
              </UiCallout>
              <p
                v-if="contextArtifactsLoading"
                class="text-xs text-fg-muted"
                role="status"
              >
                Loading file previews…
              </p>

              <UiLoadingState
                v-if="contextLoading"
                label="Loading task contexts…"
                :inline="Boolean(contexts.length)"
              />
              <UiEmptyState
                v-if="!contexts.length && !contextLoading && !contextError"
                title="No task contexts linked"
                description="Agents can link context_ref values to this task so credentials, provider scope, and files are easy to reuse."
                size="sm"
              />
              <div
                v-if="contexts.length"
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
          </div>
        </div>
        <div
          v-if="selectedResult && !ticketKey"
          class="min-w-0 space-y-3"
          data-task-result-detail
        >
          <UiLoadingState
            v-if="results?.loading"
            inline
            label="Updating results…"
          />
          <UiCallout
            v-if="results?.error || error"
            tone="warning"
          >
            {{ results?.error || error }}
            <UiButton
              size="sm"
              :loading="results?.loading || loading"
              @click="results?.error ? $emit('retryResults') : $emit('retry')"
            >
              Retry
            </UiButton>
          </UiCallout>
          <ArtifactRenderer
            v-if="selectedResult.source_kind === 'artifact'"
            :artifact="selectedResult.payload"
            embedded
          />
          <template v-else>
            <p
              v-if="resultSchemaLoading"
              role="status"
              class="text-xs text-fg-muted"
            >
              Loading field descriptions…
            </p>
            <p
              v-if="resultSchemaError"
              role="alert"
              class="text-xs text-warning-fg"
            >
              {{ resultSchemaError }}. The saved source remains available in Details.
            </p>
            <SourceDetailRenderer
              :source="selectedResult"
              :resource="resultResource"
              reading
            />
          </template>
        </div>
        <TrackerTicketDetailContent
          v-if="ticketKey"
          :key="ticketKey"
          :ticket="ticket"
          :parent-task="task"
          :tickets="tickets"
          :back-to-task="canGoBack"
          :busy="busy"
          :loading="loading"
          :error="ticketError"
          @open="$emit('openTicket', $event)"
          @back="$emit('backToTask')"
          @retry="$emit('retry')"
          @vue:mounted="enterTicket"
          @vue:unmounted="returnToTask"
        />
      </div>
      <TrackerTicketRail
        v-if="task"
        v-show="!selectedResult"
        :key="task.key"
        ref="rail"
        :tickets="tickets"
        :completed="completedCount"
        :current="current"
        :stopped="stoppedKey"
        :selected="ticketKey"
        :busy="busy"
        @graph="$emit('viewDependencies', task.key)"
        @open="$emit('openTicket', $event)"
      />
    </div>
    <template #footer>
      <div
        v-if="feedbackMessage"
        ref="feedback"
        tabindex="-1"
        class="w-full min-w-0 text-left [overflow-wrap:anywhere]"
        data-content-feedback
      >
        <UiCallout
          v-if="content.error && !content.refreshing"
          tone="warning"
          density="compact"
          role="alert"
        >
          {{ feedbackMessage }}
          <UiButton
            v-if="content.conflict"
            variant="secondary"
            size="sm"
            @click="runContentAction(content.refreshLatest)"
          >
            Load latest content
          </UiButton>
        </UiCallout>
        <p
          v-else
          role="status"
          class="text-sm text-fg-muted"
        >
          {{ feedbackMessage }}
        </p>
      </div>
      <p
        v-if="(ticketKey || selectedResult) && content.dirty"
        class="mr-auto text-xs text-fg-muted"
      >
        Task draft kept
      </p>
      <UiButton
        v-if="selectedResult || (ticketKey && canGoBack)"
        variant="ghost"
        size="sm"
        icon-left="chevron-left"
        class="task-back"
        @click="dismiss"
      >
        Back to task
      </UiButton>
      <template v-if="ticketKey && canGoBack && position >= 0">
        <UiButton
          variant="secondary"
          size="sm"
          aria-label="Previous ticket"
          icon-left="chevron-left"
          :disabled="position === 0 || busy"
          @click="stepTicket(-1)"
        >
          <span class="previous-label">Previous</span>
        </UiButton>
        <UiButton
          variant="primary"
          size="sm"
          aria-label="Next ticket"
          icon-right="chevron-right"
          :disabled="position >= tickets.length - 1 || busy"
          @click="stepTicket(1)"
        >
          Next<span class="next-label"> ticket</span>
        </UiButton>
      </template>
      <template v-else-if="!ticketKey && !selectedResult">
        <p class="task-managed mr-auto text-xs text-fg-muted">
          Status is managed by agents.
        </p>
        <RunAbortAction
          v-if="!content.locked"
          :target="taskRunAbortTarget(task)"
          :items="deliveryItems"
          :label="deliveryItems.length ? 'Task actions' : undefined"
          :trigger-text="deliveryItems.length ? 'Task actions' : undefined"
          placement="top-end"
          @refresh="$emit('retry')"
        />
        <UiButton
          :variant="current || showSave ? 'secondary' : 'primary'"
          size="sm"
          :disabled="busy"
          @click="$emit('update:modelValue', false)"
        >
          Close
        </UiButton>
        <UiButton
          v-if="task && showSave"
          variant="primary"
          size="sm"
          :disabled="!content.canSave"
          :loading="content.saving"
          @click="runContentAction(content.save)"
        >
          {{ saveLabel }}
        </UiButton>
        <UiButton
          v-else-if="current"
          variant="primary"
          size="sm"
          data-current-ticket
          icon-right="arrow-right"
          :disabled="busy"
          @click="$emit('openTicket', current)"
        >
          {{ currentLabel }}
        </UiButton>
      </template>
      <UiButton
        v-else-if="!ticketKey || !canGoBack"
        variant="secondary"
        size="sm"
        @click="$emit('update:modelValue', false)"
      >
        Close
      </UiButton>
    </template>
  </UiDialog>
  <UiConfirmDialog
    :model-value="Boolean(content.discard)"
    :title="content.discard === 'description' ? 'Discard description changes?' : 'Discard unsaved task changes?'"
    :description="content.discard === 'description'
      ? 'The saved description will replace your edits. Any additional input will stay in this draft.'
      : content.pendingIntent
        ? 'The save result is unconfirmed. Changes may already have been saved. Leaving discards the local draft.'
        : 'Leaving this task will discard the edits you haven’t saved.'"
    :confirm-label="content.discard === 'description' ? 'Discard description' : 'Discard changes'"
    cancel-label="Keep editing"
    tone="danger"
    @update:model-value="!$event && content.finishDiscard(false)"
    @confirm="content.finishDiscard(true)"
  />
</template>

<style scoped>
.work-inspection { display: grid; gap: 30px; min-width: 0; align-items: start; }
.work-inspection--split { grid-template-columns: minmax(0, 1.24fr) minmax(0, 1fr); }
.work-inspection__reading { min-width: 0; }
.tracker-task-detail :deep(.ui-segmented-control) { width: 100%; }
.tracker-task-detail :deep(.ui-segmented-control button) { flex: 1; justify-content: center; min-height: 34px; }
.tracker-task-detail :deep(.t-h3) { font-size: 16px; font-weight: 580; letter-spacing: -.016em; }
.task-overview :deep(textarea) { border-radius: 14px; }
.task-overview > section { padding-top: 17px; border-color: var(--line); }
.task-overview > section > p { font-size: 14.5px; line-height: 1.55; overflow-wrap: anywhere; }
.task-state { gap: 8px 12px; }
@media (max-width: 840px) {
  .work-inspection { display: flex; flex-direction: column; gap: 16px; }
  .work-inspection__reading { width: 100%; }
}
@media (max-width: 580px) {
  .task-managed, .previous-label, .next-label { display: none; }
  .tracker-task-detail :deep(.ui-segmented-control button) { padding-inline: 6px; font-size: 13px; }
}
</style>

<style>
.ui-dialog--detail:has(.work-inspection) {
  max-width: 986px;
  border-radius: 26px;
  .ui-dialog__header { padding: 18px 24px; }
  .ui-dialog__body { padding: 20px 24px; }
  .ui-dialog__footer { flex-wrap: wrap; max-height: 42%; overflow-y: auto; padding: 15px 24px; }
  .ui-dialog__footer .ui-button { min-height: 37px; }
}
@media (min-width: 1600px) {
  .ui-dialog--detail:has(.work-inspection) { max-width: 1050px; }
}
@media (max-width: 580px) {
  .ui-dialog__overlay:has(> .ui-dialog .work-inspection) { padding: 0; }
  .ui-dialog--detail:has(.work-inspection) {
    height: 100dvh;
    max-height: 100dvh;
    border-radius: 0;
    .ui-dialog__header { padding: 12px 14px; }
    .ui-dialog__title { font-size: 19px; }
    .ui-dialog__body { padding: 16px; }
    .ui-dialog__footer { padding: 12px; gap: 6px; }
    .ui-dialog__footer .ui-button { min-height: 40px; }
    .ui-dialog__footer .task-back { margin-right: auto; }
  }
}
</style>
