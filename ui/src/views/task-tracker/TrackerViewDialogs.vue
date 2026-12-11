<script setup lang="ts">
import { computed, ref, type UnwrapNestedRefs } from 'vue'
import type { LibrarySource } from '@/lib/librarySources'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { useStackOsResourcesStore } from '@/stores/stackosResources'
import TrackerCreateTaskDialog from './TrackerCreateTaskDialog.vue'
import TrackerTaskDetailDialog from './TrackerTaskDetailDialog.vue'
import TrackerTicketDetailPanel from './TrackerTicketDetailPanel.vue'
import type {
  CreateManualTaskDraft,
  InlineDeliveryAgentsDraft,
  UnresolvedDeliveryTarget,
  useServerWorkControls,
} from './useServerWorkControls'
import type { useTaskActivity } from './useTaskActivity'
import type { useTaskResults } from './useTaskResults'
import type { useTrackerExecutionContexts } from './useTrackerExecutionContexts'
import type { TrackerGraphTicketSelection } from './viewTypes'

type ServerWorkControls = ReturnType<typeof useServerWorkControls>
type ExecutionContexts = ReturnType<typeof useTrackerExecutionContexts>
type TaskActivityState = UnwrapNestedRefs<ReturnType<typeof useTaskActivity>>
type TaskResultsState = UnwrapNestedRefs<ReturnType<typeof useTaskResults>>

const props = defineProps<{
  projectId: number
  isReadOnly: boolean
  isCatalogue: boolean
  serverWorkEnabled: boolean
  createTaskOpen: boolean
  detailTaskKey: string
  detailTicketKey: string
  detailTask: TrackerTask | null
  detailTickets: TrackerTicket[]
  detailTicket: TrackerTicket | null
  detailLoading: boolean
  detailError: string | null
  refreshContent: ((taskKey: string) => Promise<TrackerTask>) | null
  contexts: ExecutionContexts
  activity: TaskActivityState
  results: TaskResultsState
  serverWork: ServerWorkControls
  sessionKey: string
  graphInspectorVisible: boolean
  graphDetailTicket: TrackerTicket | null
  graphDetailTask: TrackerTask | null
  graphSelectedTicket: TrackerGraphTicketSelection | null
}>()

const emit = defineEmits<{
  'update:createTaskOpen': [open: boolean]
  'update:selectedConnectionId': [connectionId: string]
  'update:graphDetailPanelOpen': [open: boolean]
  closeDetail: []
  contextDemand: [open: boolean]
  viewDependencies: [taskKey: string]
  openTicket: [ticket: TrackerTicket]
  backToTask: []
  retryDetail: []
  retryGraphDetail: []
}>()

const taskDialog = ref<{
  confirmLeave: () => boolean
  syncTask: (task: TrackerTask | null) => void
  prepareInspection: (ticketKey: string) => void
} | null>(null)

const resultResources = useStackOsResourcesStore()
const detailUnresolvedTargets = computed(() => props.serverWork.unresolvedForTask(props.detailTask))

function inspectResult(source: LibrarySource): void {
  if (props.isCatalogue) return
  if (source.source_kind === 'resource_record') void resultResources.refreshSchemas(props.projectId)
}

async function submitCreateTask(draft: CreateManualTaskDraft): Promise<void> {
  if (await props.serverWork.createTask(draft)) emit('update:createTaskOpen', false)
}

async function refreshUncertainCreate(taskKey: string): Promise<void> {
  if (await props.serverWork.refreshUncertainCreate(taskKey)) emit('update:createTaskOpen', false)
}

async function startConnectedDelivery(inlineAgents?: InlineDeliveryAgentsDraft): Promise<void> {
  if (!props.detailTask) return
  await props.serverWork.startDelivery(props.detailTask, props.detailTickets, inlineAgents)
}

async function stopConnectedDelivery(): Promise<void> {
  if (!props.detailTask) return
  await props.serverWork.stopDelivery(props.detailTask)
}

async function reconcileConnectedOutcome(payload: {
  target: UnresolvedDeliveryTarget
  confirmedStopped: boolean
  outcomeNote: string
}): Promise<void> {
  if (!props.detailTask) return
  await props.serverWork.reconcileOutcome(
    props.detailTask,
    payload.target,
    payload.confirmedStopped,
    payload.outcomeNote,
  )
}

defineExpose({
  confirmLeave: () => taskDialog.value?.confirmLeave?.() ?? true,
  syncTask: (task: TrackerTask | null) => { taskDialog.value?.syncTask?.(task) },
  prepareInspection: (ticketKey: string) => { taskDialog.value?.prepareInspection?.(ticketKey) },
})
</script>

<template>
  <TrackerCreateTaskDialog
    v-if="serverWorkEnabled"
    :model-value="createTaskOpen"
    :pending="serverWork.creating.value"
    :error="serverWork.createError.value"
    :uncertain="serverWork.createUncertain.value"
    @update:model-value="emit('update:createTaskOpen', $event)"
    @submit="submitCreateTask"
    @refresh-uncertain="refreshUncertainCreate"
  />
  <TrackerTaskDetailDialog
    ref="taskDialog"
    :read-only="isReadOnly"
    :catalogue-mode="isCatalogue"
    :server-delivery-enabled="serverWorkEnabled"
    :model-value="Boolean(detailTaskKey || detailTicketKey)"
    :task="detailTask"
    :tickets="detailTickets"
    :loading="detailLoading"
    :error="detailError"
    :ticket-key="detailTicketKey"
    :ticket="detailTicket"
    :can-go-back="Boolean(detailTaskKey)"
    :ticket-error="!detailLoading && !detailTicket ? detailError ?? 'This ticket is no longer available in the selected task.' : null"
    :refresh-content="refreshContent"
    :contexts="contexts.contexts.value"
    :context-artifacts="contexts.artifacts.value"
    :context-page-info="contexts.pageInfo.value"
    :context-artifact-page-info="contexts.artifactPageInfo.value"
    :context-loading="contexts.loading.value"
    :context-artifacts-loading="contexts.artifactsLoading.value"
    :context-error="contexts.error.value"
    :activity="activity"
    :results="results"
    :result-resources="resultResources.resources"
    :result-schema-loading="resultResources.schemaLoading"
    :result-schema-error="resultResources.schemaError"
    :computers="serverWork.computers.value"
    :computer-options="serverWork.computerOptions.value"
    :selected-connection-id="serverWork.selectedConnectionId.value"
    :computers-loading="serverWork.computersLoading.value"
    :computers-error="serverWork.computersError.value"
    :starting-delivery="serverWork.startingDelivery.value"
    :delivery-error="serverWork.deliveryError.value"
    :delivery-notice="serverWork.deliveryNotice.value"
    :stopping-delivery="serverWork.stoppingDelivery.value"
    :stop-error="serverWork.stopError.value"
    :stop-notice="serverWork.stopNotice.value"
    :unresolved-targets="detailUnresolvedTargets"
    :reconciling="serverWork.reconciling.value"
    :reconcile-error="serverWork.reconcileError.value"
    :reconcile-notice="serverWork.reconcileNotice.value"
    :session-key="sessionKey"
    @context-demand="emit('contextDemand', $event)"
    @update:model-value="!$event && emit('closeDetail')"
    @view-dependencies="emit('viewDependencies', $event)"
    @open-ticket="emit('openTicket', $event)"
    @back-to-task="emit('backToTask')"
    @retry="emit('retryDetail')"
    @more-results="!isReadOnly && results.more()"
    @retry-results="!isReadOnly && results.retry()"
    @more-history="!isReadOnly && activity.more()"
    @retry-history="!isReadOnly && activity.retry()"
    @inspect-result="inspectResult"
    @update:selected-connection-id="emit('update:selectedConnectionId', $event)"
    @refresh-computers="serverWork.refreshComputers()"
    @start-delivery="startConnectedDelivery"
    @stop-delivery="stopConnectedDelivery"
    @reconcile-outcome="reconcileConnectedOutcome"
  />
  <TrackerTicketDetailPanel
    v-if="!isCatalogue"
    :model-value="graphInspectorVisible"
    :ticket="graphDetailTicket"
    :parent-task="graphDetailTask"
    :loading="detailLoading"
    :error="detailError"
    :title="graphSelectedTicket?.title ?? 'Ticket details'"
    :description="graphSelectedTicket?.key"
    @update:model-value="emit('update:graphDetailPanelOpen', $event)"
    @retry="emit('retryGraphDetail')"
  />
</template>
