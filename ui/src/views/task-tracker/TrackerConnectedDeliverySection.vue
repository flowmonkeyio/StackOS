<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import {
  UiButton,
  UiCallout,
  UiCheckbox,
  UiConfirmDialog,
  UiFormField,
  UiInput,
  UiSelect,
  UiTextarea,
} from '@/components/ui'
import { taskDeliveryState } from '@/lib/task-tracker/delivery'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import {
  allowsInlineDeliveryAgents,
  computerStatusLabel,
  validateInlineDeliveryAgents,
  type ConnectedComputer,
  type InlineDeliveryAgentsDraft,
  type UnresolvedDeliveryTarget,
} from './useServerWorkControls'

const props = withDefaults(
  defineProps<{
    task: TrackerTask
    tickets: TrackerTicket[]
    computers: ConnectedComputer[]
    computerOptions: Array<{ value: string; label: string; disabled?: boolean }>
    selectedConnectionId: string
    computersLoading: boolean
    computersError: string | null
    startingDelivery: boolean
    deliveryError: string | null
    deliveryNotice: string | null
    stoppingDelivery?: boolean
    stopError?: string | null
    stopNotice?: string | null
    unresolvedTargets: UnresolvedDeliveryTarget[]
    reconciling: boolean
    reconcileError: string | null
    reconcileNotice: string | null
    catalogueMode?: boolean
    serverMode?: boolean
    sessionKey?: string
  }>(),
  {
    stoppingDelivery: false,
    stopError: null,
    stopNotice: null,
    catalogueMode: false,
    serverMode: undefined,
    sessionKey: '',
  },
)

const emit = defineEmits<{
  (e: 'update:selectedConnectionId', value: string): void
  (e: 'refreshComputers'): void
  (e: 'startDelivery', inlineAgents?: InlineDeliveryAgentsDraft): void
  (e: 'stopDelivery'): void
  (e: 'reconcile', payload: { target: UnresolvedDeliveryTarget; confirmedStopped: boolean; outcomeNote: string }): void
}>()

const confirmedStopped = ref(false)
const outcomeNote = ref('')
const confirmStopOpen = ref(false)
const deliveryAgentName = ref('')
const deliveryAgentInstructions = ref('')
const reviewAgentName = ref('')
const reviewAgentInstructions = ref('')

function resetInlineAgents(): void {
  deliveryAgentName.value = ''
  deliveryAgentInstructions.value = ''
  reviewAgentName.value = ''
  reviewAgentInstructions.value = ''
}

const isServerMode = computed(() => props.serverMode ?? props.catalogueMode)
const showInlineAgents = computed(() => allowsInlineDeliveryAgents(props.task, isServerMode.value))
const inlineAgentsDraft = computed<InlineDeliveryAgentsDraft>(() => ({
  deliveryName: deliveryAgentName.value,
  deliveryInstructions: deliveryAgentInstructions.value,
  reviewName: reviewAgentName.value,
  reviewInstructions: reviewAgentInstructions.value,
}))
const inlineAgentsValidation = computed(() =>
  showInlineAgents.value
    ? validateInlineDeliveryAgents(inlineAgentsDraft.value)
    : { state: 'empty' as const, valid: true as const, error: null, payload: null },
)
const inlineAgentsStarted = computed(
  () => showInlineAgents.value && inlineAgentsValidation.value.state !== 'empty',
)
const deliveryNameError = computed(() =>
  inlineAgentsStarted.value && !deliveryAgentName.value.trim()
    ? 'Enter a delivery agent name.'
    : null,
)
const deliveryInstructionsError = computed(() =>
  inlineAgentsStarted.value && !deliveryAgentInstructions.value.trim()
    ? 'Enter delivery agent instructions.'
    : null,
)
const reviewNameError = computed(() => {
  if (!inlineAgentsStarted.value) return null
  const review = reviewAgentName.value.trim()
  if (!review) return 'Enter a review agent name.'
  if (review === deliveryAgentName.value.trim()) {
    return 'Review agent name must differ from delivery agent name.'
  }
  return null
})
const reviewInstructionsError = computed(() =>
  inlineAgentsStarted.value && !reviewAgentInstructions.value.trim()
    ? 'Enter review agent instructions.'
    : null,
)

const delivery = computed(() => taskDeliveryState(props.task))
const terminal = computed(() => isTerminalTrackerStatus(props.task.status))
const deliveryActive = computed(
  () => delivery.value?.status === 'queued' || delivery.value?.status === 'running',
)
const isWorkflowTask = computed(
  () => props.task.source_kind === 'workflow' || typeof props.task.source_json?.run_plan_id === 'number',
)
const canStopDelivery = computed(
  () => !terminal.value && deliveryActive.value && !isWorkflowTask.value,
)

const primaryUnresolved = computed(() => props.unresolvedTargets[0] ?? null)
const targetIdentity = () =>
  JSON.stringify([
    props.task.project_id,
    props.task.key,
    props.sessionKey,
    primaryUnresolved.value?.connection_id ?? '',
    primaryUnresolved.value?.handoff_id ?? '',
    primaryUnresolved.value?.invocation_id ?? '',
  ])
const inlineAgentsIdentity = () =>
  JSON.stringify([
    props.task.project_id,
    props.task.key,
    props.sessionKey,
    isServerMode.value,
    showInlineAgents.value,
  ])
const stopDialogIdentity = () =>
  JSON.stringify([
    props.task.project_id,
    props.task.key,
    props.sessionKey,
    canStopDelivery.value,
    Boolean(props.stopNotice),
  ])
let currentIdentity = targetIdentity()
let currentInlineAgentsIdentity = inlineAgentsIdentity()
let currentStopDialogIdentity = stopDialogIdentity()
let lastStopTaskKey = props.task.key
let lastStopSessionKey = props.sessionKey

onBeforeUpdate(() => {
  const nextIdentity = targetIdentity()
  if (nextIdentity !== currentIdentity) {
    currentIdentity = nextIdentity
    confirmedStopped.value = false
    outcomeNote.value = ''
  }
  const nextInlineIdentity = inlineAgentsIdentity()
  if (nextInlineIdentity !== currentInlineAgentsIdentity) {
    currentInlineAgentsIdentity = nextInlineIdentity
    resetInlineAgents()
  }
  const nextStopIdentity = stopDialogIdentity()
  if (nextStopIdentity !== currentStopDialogIdentity) {
    currentStopDialogIdentity = nextStopIdentity
    if (
      !canStopDelivery.value ||
      props.stopNotice ||
      props.task.key !== lastStopTaskKey ||
      props.sessionKey !== lastStopSessionKey
    ) {
      confirmStopOpen.value = false
    }
    lastStopTaskKey = props.task.key
    lastStopSessionKey = props.sessionKey
  }
})

const inBacklog = computed(
  () => props.task.board_column === 'backlog' && delivery.value?.status !== 'stopped',
)
const selectedComputer = computed(
  () => props.computers.find((item) => item.connection_id === props.selectedConnectionId) ?? null,
)
const recordedConnectionId = computed(() => {
  const raw = props.task.metadata_json?.delivery
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const id = (raw as Record<string, unknown>).connection_id
  return typeof id === 'string' && id.length === 36 ? id : null
})
const hasUnresolved = computed(
  () => props.unresolvedTargets.length > 0 || Boolean(delivery.value?.needsAttention),
)
const canStartDelivery = computed(
  () =>
    !terminal.value &&
    !deliveryActive.value &&
    !inBacklog.value &&
    !hasUnresolved.value &&
    !props.startingDelivery &&
    !props.stoppingDelivery &&
    !props.reconciling &&
    Boolean(selectedComputer.value && selectedComputer.value.status === 'authorized') &&
    inlineAgentsValidation.value.valid,
)

function submitStartDelivery(): void {
  if (!canStartDelivery.value) return
  emit('startDelivery', showInlineAgents.value ? { ...inlineAgentsDraft.value } : undefined)
}

function submitStopDelivery(): void {
  if (!canStopDelivery.value || props.stoppingDelivery || props.startingDelivery || props.reconciling) return
  emit('stopDelivery')
}

const canReconcile = computed(() => {
  const target = primaryUnresolved.value
  return Boolean(
    target &&
      target.handoff_id &&
      target.handoff_id.trim().length > 0 &&
      target.connection_id.length === 36 &&
      confirmedStopped.value &&
      outcomeNote.value.trim().length > 0 &&
      !props.reconciling &&
      !props.startingDelivery &&
      !props.stoppingDelivery,
  )
})

function submitReconcile(): void {
  const target = primaryUnresolved.value
  if (!target || !canReconcile.value) return
  emit('reconcile', {
    target,
    confirmedStopped: true,
    outcomeNote: outcomeNote.value.trim(),
  })
}
</script>

<template>
  <section
    class="space-y-3 border-t border-subtle pt-4"
    aria-label="Connected delivery"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="t-h3 text-fg-strong">
        Connected delivery
      </h3>
      <UiButton
        variant="secondary"
        size="sm"
        :loading="computersLoading"
        :disabled="startingDelivery || stoppingDelivery || reconciling"
        @click="$emit('refreshComputers')"
      >
        Refresh computers
      </UiButton>
    </div>

    <UiCallout
      v-if="computersError"
      tone="warning"
      density="compact"
      title="Computers unavailable"
    >
      {{ computersError }}
    </UiCallout>

    <div
      v-if="primaryUnresolved"
      class="space-y-3 rounded-lg border border-warning-border bg-warning-subtle px-3 py-3"
      data-reconcile-section
    >
      <div class="space-y-1">
        <p class="text-sm font-medium text-warning-fg">
          Uncertain outcome requires explicit reconciliation
        </p>
        <p class="text-xs text-fg-default">
          {{ primaryUnresolved.needed_action || 'Confirm the native outcome and that StackOS-owned work has stopped on the computer before clearing this admission fence.' }}
        </p>
        <p class="font-mono text-xs text-fg-muted">
          Computer {{ primaryUnresolved.connection_id }} · Handoff {{ primaryUnresolved.handoff_id || 'missing' }} · Invocation {{ primaryUnresolved.invocation_id ?? 'none' }}
        </p>
      </div>

      <UiCallout
        v-if="reconcileError"
        tone="danger"
        density="compact"
      >
        {{ reconcileError }}
      </UiCallout>

      <UiCheckbox
        v-model="confirmedStopped"
        label="I confirmed that native work has stopped on this computer."
        :disabled="reconciling || startingDelivery"
      />

      <UiFormField
        label="Outcome note"
        :input-id="`reconcile-note-${task.key}`"
        required
      >
        <UiTextarea
          :id="`reconcile-note-${task.key}`"
          v-model="outcomeNote"
          data-reconcile-note
          :rows="2"
          resize="none"
          :maxlength="2000"
          placeholder="Record what you inspected on the computer…"
          :disabled="reconciling || startingDelivery"
        />
      </UiFormField>

      <div class="flex items-center justify-end">
        <UiButton
          variant="primary"
          size="sm"
          data-reconcile-submit
          :loading="reconciling"
          :disabled="!canReconcile"
          @click="submitReconcile"
        >
          Reconcile uncertain outcome
        </UiButton>
      </div>
    </div>

    <p
      v-if="reconcileNotice"
      role="status"
      class="text-xs text-success-fg"
    >
      {{ reconcileNotice }}
    </p>

    <UiCallout
      v-if="deliveryError"
      tone="danger"
      density="compact"
    >
      {{ deliveryError }}
    </UiCallout>

    <p
      v-if="deliveryNotice"
      role="status"
      class="text-xs text-success-fg"
    >
      {{ deliveryNotice }}
    </p>

    <UiCallout
      v-if="stopError && !confirmStopOpen"
      tone="danger"
      density="compact"
      title="Stop not confirmed"
    >
      {{ stopError }}
    </UiCallout>

    <p
      v-if="stopNotice"
      role="status"
      class="text-xs text-success-fg"
    >
      {{ stopNotice }}
    </p>

    <div
      v-if="!terminal && !deliveryActive"
      class="space-y-3"
      data-start-delivery-controls
    >
      <p
        v-if="inBacklog"
        class="text-xs text-fg-muted"
      >
        Move this task to Todo before starting connected delivery.
      </p>
      <p
        v-if="recordedConnectionId"
        class="text-xs text-fg-muted"
      >
        Previous delivery computer: <span class="font-mono">{{ recordedConnectionId }}</span>
      </p>

      <UiFormField
        label="Computer"
        :input-id="`delivery-computer-${task.key}`"
        help="Choose a connected computer explicitly. StackOS never selects a default computer."
      >
        <UiSelect
          :id="`delivery-computer-${task.key}`"
          :model-value="selectedConnectionId"
          :options="computerOptions"
          placeholder="Choose a computer"
          searchable
          :disabled="startingDelivery || reconciling || computersLoading"
          @update:model-value="$emit('update:selectedConnectionId', String($event ?? ''))"
        />
      </UiFormField>

      <p
        v-if="!computersLoading && !computers.length && !computersError"
        class="text-xs text-fg-muted"
      >
        No computer is authorized for this project. Connect a computer using the existing setup instructions.
      </p>
      <p
        v-else-if="selectedComputer && selectedComputer.connection_state !== 'connected'"
        class="text-xs text-warning-fg"
      >
        Selected computer status: {{ computerStatusLabel(selectedComputer) }}.
      </p>

      <div
        v-if="showInlineAgents"
        role="group"
        :aria-labelledby="`inline-agents-heading-${task.key}`"
        class="space-y-3 rounded-lg border border-subtle bg-bg-surface-alt px-3 py-3"
        data-inline-delivery-agents
      >
        <div class="space-y-1">
          <p
            :id="`inline-agents-heading-${task.key}`"
            class="text-xs font-medium text-fg-strong"
          >
            Inline Codex agents (optional)
          </p>
          <p class="text-xs text-fg-muted">
            Leave all four fields blank to use project delivery defaults, or specify distinct Codex delivery and review agents for this task.
          </p>
        </div>

        <div class="grid gap-3 md:grid-cols-2">
          <UiFormField
            label="Delivery agent name"
            :input-id="`delivery-agent-name-${task.key}`"
            :required="inlineAgentsStarted"
            :error="deliveryNameError"
          >
            <UiInput
              :id="`delivery-agent-name-${task.key}`"
              :model-value="deliveryAgentName"
              data-delivery-agent-name
              placeholder="e.g. codex-delivery"
              :disabled="startingDelivery || reconciling"
              @update:model-value="deliveryAgentName = String($event ?? '')"
            />
          </UiFormField>

          <UiFormField
            label="Review agent name"
            :input-id="`review-agent-name-${task.key}`"
            :required="inlineAgentsStarted"
            :error="reviewNameError"
          >
            <UiInput
              :id="`review-agent-name-${task.key}`"
              :model-value="reviewAgentName"
              data-review-agent-name
              placeholder="e.g. codex-review"
              :disabled="startingDelivery || reconciling"
              @update:model-value="reviewAgentName = String($event ?? '')"
            />
          </UiFormField>
        </div>

        <UiFormField
          label="Delivery agent instructions"
          :input-id="`delivery-agent-instructions-${task.key}`"
          :required="inlineAgentsStarted"
          :error="deliveryInstructionsError"
        >
          <UiTextarea
            :id="`delivery-agent-instructions-${task.key}`"
            v-model="deliveryAgentInstructions"
            data-delivery-agent-instructions
            :rows="2"
            resize="none"
            placeholder="Role instructions for implementing this task…"
            :disabled="startingDelivery || reconciling"
          />
        </UiFormField>

        <UiFormField
          label="Review agent instructions"
          :input-id="`review-agent-instructions-${task.key}`"
          :required="inlineAgentsStarted"
          :error="reviewInstructionsError"
        >
          <UiTextarea
            :id="`review-agent-instructions-${task.key}`"
            v-model="reviewAgentInstructions"
            data-review-agent-instructions
            :rows="2"
            resize="none"
            placeholder="Role instructions for independent review…"
            :disabled="startingDelivery || reconciling"
          />
        </UiFormField>

        <p
          v-if="inlineAgentsValidation.error"
          role="alert"
          data-inline-agents-error
          class="text-xs text-danger-fg"
        >
          {{ inlineAgentsValidation.error }}
        </p>
      </div>

      <div class="flex items-center justify-end">
        <UiButton
          variant="primary"
          size="sm"
          data-start-delivery
          :loading="startingDelivery"
          :disabled="!canStartDelivery"
          @click="submitStartDelivery"
        >
          Start delivery
        </UiButton>
      </div>
    </div>

    <div
      v-else-if="deliveryActive"
      class="flex flex-wrap items-center justify-between gap-2"
    >
      <p class="text-xs text-fg-muted">
        Connected delivery is currently {{ delivery?.status }}.
      </p>
      <UiButton
        v-if="canStopDelivery"
        variant="danger"
        size="sm"
        data-stop-delivery
        :loading="stoppingDelivery"
        :disabled="startingDelivery || reconciling"
        @click="confirmStopOpen = true"
      >
        Stop delivery
      </UiButton>
    </div>
    <p
      v-else
      class="text-xs text-fg-muted"
    >
      Completed or closed tasks cannot start connected delivery.
    </p>
    <UiConfirmDialog
      :model-value="confirmStopOpen && canStopDelivery"
      title="Stop connected delivery?"
      description="Stops StackOS-owned connected delivery for this task and rejects the task. External agent sessions stay open. Completed work is kept."
      confirm-label="Stop delivery"
      tone="danger"
      :loading="stoppingDelivery"
      @update:model-value="!$event && !stoppingDelivery && (confirmStopOpen = false)"
      @confirm="submitStopDelivery"
    >
      <UiCallout
        v-if="stopError"
        tone="danger"
        density="compact"
        title="Stop not confirmed"
      >
        {{ stopError }}
      </UiCallout>
    </UiConfirmDialog>
  </section>
</template>
