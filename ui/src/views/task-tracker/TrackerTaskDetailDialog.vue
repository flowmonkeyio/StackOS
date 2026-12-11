<script setup lang="ts">
import { computed, nextTick, onBeforeUpdate, reactive, ref, toRef } from 'vue'
import { UiButton, UiCallout, UiDialog, UiLoadingState } from '@/components/ui'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { useTrackerTaskContent } from './useTrackerTaskContent'
import TrackerTicketDetailContent from './TrackerTicketDetailContent.vue'
import TrackerConnectedDeliverySection from './TrackerConnectedDeliverySection.vue'
import TrackerTaskResults from './TrackerTaskResults.vue'
import TrackerTaskHistory from './TrackerTaskHistory.vue'
import TrackerTaskDetailSummary from './TrackerTaskDetailSummary.vue'
import TrackerTaskDetailContent from './TrackerTaskDetailContent.vue'
import TrackerTaskDetailMoreDetails from './TrackerTaskDetailMoreDetails.vue'
import TrackerTaskDetailResultView from './TrackerTaskDetailResultView.vue'
import TrackerTaskDetailFooter from './TrackerTaskDetailFooter.vue'
import type { SchemaResourceOut, SchemaTaskActivityItem, SchemaTaskResultItem } from '@/api'
import type { LibrarySource } from '@/lib/librarySources'
import type { TaskInspectionPageState } from './useTaskInspectionPage'
import type { ConnectedComputer, InlineDeliveryAgentsDraft, UnresolvedDeliveryTarget } from './useServerWorkControls'
import type {
  TaskExecutionContext,
  TaskExecutionContextArtifact,
  TaskExecutionContextArtifactPageInfo,
  TaskExecutionContextPageInfo,
} from './executionContextTypes'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    readOnly?: boolean
    catalogueMode?: boolean
    serverDeliveryEnabled?: boolean
    task: TrackerTask | null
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
    computers?: ConnectedComputer[]
    computerOptions?: Array<{ value: string; label: string; disabled?: boolean }>
    selectedConnectionId?: string
    computersLoading?: boolean
    computersError?: string | null
    startingDelivery?: boolean
    deliveryError?: string | null
    deliveryNotice?: string | null
    stoppingDelivery?: boolean
    stopError?: string | null
    stopNotice?: string | null
    unresolvedTargets?: UnresolvedDeliveryTarget[]
    reconciling?: boolean
    reconcileError?: string | null
    reconcileNotice?: string | null
    sessionKey?: string
  }>(),
  {
    contexts: () => [], readOnly: false, catalogueMode: false, serverDeliveryEnabled: false,
    tickets: () => [], loading: false, error: null, ticketKey: '', ticket: null, ticketError: null,
    canGoBack: true, refreshContent: null, contextArtifacts: () => ({}), contextPageInfo: null,
    contextArtifactPageInfo: () => ({}), contextLoading: false, contextArtifactsLoading: false,
    contextError: null, activity: undefined, results: undefined, resultResources: () => [],
    resultSchemaError: null, resultSchemaLoading: false, computers: () => [],
    computerOptions: () => [], selectedConnectionId: '', computersLoading: false,
    computersError: null, startingDelivery: false, deliveryError: null, deliveryNotice: null,
    stoppingDelivery: false, stopError: null, stopNotice: null, unresolvedTargets: () => [],
    reconciling: false, reconcileError: null, reconcileNotice: null, sessionKey: '',
  },
)

defineEmits<{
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
  (e: 'update:selectedConnectionId', value: string): void
  (e: 'refreshComputers'): void
  (e: 'startDelivery', inlineAgents?: InlineDeliveryAgentsDraft): void
  (e: 'stopDelivery'): void
  (e: 'reconcileOutcome', payload: { target: UnresolvedDeliveryTarget; confirmedStopped: boolean; outcomeNote: string }): void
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
const footerRef = ref<{ focusFeedback: () => void } | null>(null)
const selectedResult = ref<LibrarySource | null>(null)
const resultResource = computed(() => {
  const source = selectedResult.value
  return source?.source_kind === 'resource_record'
    ? props.resultResources.find((resource) => resource.id === source.payload.resource_id) ?? null
    : null
})
const completedCount = computed(() => props.tickets.filter((ticket) => ticket.status === 'complete').length)
const contextProps = computed(() => ({
  contexts: props.contexts, contextArtifacts: props.contextArtifacts,
  contextPageInfo: props.contextPageInfo, contextArtifactPageInfo: props.contextArtifactPageInfo,
  contextLoading: props.contextLoading, contextArtifactsLoading: props.contextArtifactsLoading,
  contextError: props.contextError,
}))
const deliveryProps = computed(() => ({
  computers: props.computers, computerOptions: props.computerOptions,
  selectedConnectionId: props.selectedConnectionId, computersLoading: props.computersLoading,
  computersError: props.computersError, startingDelivery: props.startingDelivery,
  deliveryError: props.deliveryError, deliveryNotice: props.deliveryNotice,
  stoppingDelivery: props.stoppingDelivery, stopError: props.stopError,
  stopNotice: props.stopNotice, unresolvedTargets: props.unresolvedTargets,
  reconciling: props.reconciling, reconcileError: props.reconcileError,
  reconcileNotice: props.reconcileNotice, catalogueMode: props.catalogueMode,
  serverMode: props.serverDeliveryEnabled, sessionKey: props.sessionKey,
}))

let taskScroll = 0
let returnFocus: HTMLElement | null = null
let currentTaskKey = props.task ? `${props.task.project_id}:${props.task.key}` : ''
let renderedTask = props.task

function syncTask(task: TrackerTask | null): void {
  renderedTask = task
  const identity = task ? `${task.project_id}:${task.key}` : ''
  if (identity !== currentTaskKey) {
    currentTaskKey = identity
    selectedResult.value = null
    taskScroll = 0
    returnFocus = null
    if (frame.value?.body) frame.value.body.scrollTop = 0
  }
  content.syncTask(task)
}
onBeforeUpdate(() => {
  if (props.task !== renderedTask) syncTask(props.task)
})

function prepareInspection(nextTicketKey: string): void {
  if (!props.ticketKey && nextTicketKey) {
    taskScroll = frame.value?.body?.scrollTop ?? 0
    returnFocus = taskPane.value?.contains(document.activeElement) ? document.activeElement as HTMLElement : null
  }
}

async function openResult(source: LibrarySource): Promise<void> {
  taskScroll = frame.value?.body?.scrollTop ?? 0
  returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  selectedResult.value = source
  await nextTick()
  if (frame.value?.body) frame.value.body.scrollTop = 0
  frame.value?.focusTitle()
}

async function closeResult(): Promise<void> {
  selectedResult.value = null
  await returnToTask()
}

async function enterTicket(): Promise<void> {
  // Let the dialog's initial focus lifecycle finish before focusing this inspection.
  await nextTick()
  await nextTick()
  if (!props.modelValue || !props.ticketKey) return
  if (frame.value?.body) frame.value.body.scrollTop = 0
  frame.value?.focusTitle()
}

async function returnToTask(): Promise<void> {
  await nextTick()
  if (!props.modelValue || props.ticketKey) return
  if (frame.value?.body) frame.value.body.scrollTop = taskScroll
  if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true })
  else frame.value?.focusTitle()
}

async function beginEdit(): Promise<void> {
  content.beginEdit()
  await nextTick()
  taskPane.value?.querySelector<HTMLTextAreaElement>('[data-description-editor]')?.focus()
}

async function cancelEdit(): Promise<void> {
  content.cancelEdit()
  await nextTick()
  if (!content.editing) taskPane.value?.querySelector<HTMLElement>('[data-edit-content]')?.focus({ preventScroll: true })
}

async function runContentAction(action: () => Promise<void>): Promise<void> {
  const task = props.task
  if (!task) return
  const focusFeedback = () => {
    if (props.modelValue && !props.ticketKey && props.task?.key === task.key && props.task.project_id === task.project_id) {
      footerRef.value?.focusFeedback()
    }
  }
  const request = action()
  await nextTick()
  focusFeedback()
  await request
  await nextTick()
  focusFeedback()
}

defineExpose({ confirmLeave: content.confirmLeave, syncTask, prepareInspection })
</script>

<template>
  <UiDialog
    ref="frame"
    :model-value="modelValue"
    :title="ticketKey ? ticket?.title ?? 'Ticket details' : selectedResult?.title ?? task?.title ?? 'Task detail'"
    :description="ticketKey ? ticketKey : task ? readOnly ? `Project #${task.project_id} · Task #${task.id} · ${task.key}` : `Task #${task.id}` : undefined"
    size="lg"
    layout="detail"
    scroll-body
    @update:model-value="$emit('update:modelValue', $event)"
  >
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
          @click="$emit('retry')"
        >
          Retry
        </UiButton>
      </UiCallout>
      <div
        v-if="task"
        class="space-y-5"
      >
        <TrackerTaskDetailSummary
          :task="task"
          :tickets="tickets"
          :completed-count="completedCount"
          :read-only="readOnly"
          @open-ticket="$emit('openTicket', $event)"
        />
        <TrackerTaskDetailContent
          v-model:description="content.description"
          v-model:additional-input="content.additionalInput"
          :task="task"
          :tickets="tickets"
          :completed-count="completedCount"
          :read-only="readOnly"
          :can-edit="Boolean(refreshContent)"
          :editing="content.editing"
          :locked="content.locked"
          :latest-description="content.latestDescription"
          @begin-edit="beginEdit"
          @cancel-edit="cancelEdit"
          @open-ticket="$emit('openTicket', $event)"
        >
          <template #tickets-action>
            <UiButton
              v-if="!readOnly && !catalogueMode"
              variant="secondary"
              size="sm"
              icon-left="git-branch"
              @click="$emit('viewDependencies', task.key)"
            >
              View graph
            </UiButton>
          </template>
        </TrackerTaskDetailContent>
        <TrackerConnectedDeliverySection
          v-if="!readOnly && serverDeliveryEnabled"
          :task="task"
          :tickets="tickets"
          v-bind="deliveryProps"
          @update:selected-connection-id="$emit('update:selectedConnectionId', $event)"
          @refresh-computers="$emit('refreshComputers')"
          @start-delivery="$emit('startDelivery', $event)"
          @stop-delivery="$emit('stopDelivery')"
          @reconcile="$emit('reconcileOutcome', $event)"
        />
        <TrackerTaskDetailMoreDetails
          v-if="!readOnly"
          :task="task"
          :catalogue-mode="catalogueMode"
          :server-delivery-enabled="serverDeliveryEnabled"
          v-bind="contextProps"
          @context-demand="$emit('contextDemand', $event)"
        />
        <TrackerTaskResults
          v-if="!readOnly"
          :state="results"
          @open="openResult($event); $emit('inspectResult', $event)"
          @more="$emit('moreResults')"
          @retry="$emit('retryResults')"
        />
        <TrackerTaskHistory
          v-if="!readOnly"
          :key="`${task.project_id}:${task.key}`"
          :state="activity"
          @more="$emit('moreHistory')"
          @retry="$emit('retryHistory')"
        />
      </div>
    </div>
    <TrackerTaskDetailResultView
      v-if="!readOnly && selectedResult && !ticketKey"
      :source="selectedResult"
      :resource="resultResource"
      :schema-loading="resultSchemaLoading"
      :schema-error="resultSchemaError"
    />
    <TrackerTicketDetailContent
      v-if="!readOnly && ticketKey"
      :key="ticketKey"
      :ticket="ticket"
      :parent-task="task"
      :loading="loading"
      :error="ticketError"
      @vue:mounted="enterTicket"
      @vue:unmounted="returnToTask"
    />
    <template #footer>
      <TrackerTaskDetailFooter
        ref="footerRef"
        :task="task"
        :content="content"
        :read-only="readOnly"
        :catalogue-mode="catalogueMode"
        :loading="loading"
        :ticket-key="ticketKey"
        :has-selected-result="Boolean(selectedResult)"
        :can-edit="Boolean(refreshContent)"
        @refresh-latest="runContentAction(content.refreshLatest)"
        @retry="$emit('retry')"
        @close="$emit('update:modelValue', false)"
        @save="runContentAction(content.save)"
      >
        <template #back>
          <UiButton
            v-if="(selectedResult && !ticketKey) || (ticketKey && canGoBack)"
            variant="ghost"
            size="sm"
            class="mr-auto"
            @click="selectedResult && !ticketKey ? closeResult() : $emit('backToTask')"
          >
            Back to task
          </UiButton>
        </template>
      </TrackerTaskDetailFooter>
    </template>
  </UiDialog>
</template>
