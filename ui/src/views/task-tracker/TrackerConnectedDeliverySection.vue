<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import {
  UiButton,
  UiCallout,
  UiCheckbox,
  UiFormField,
  UiSelect,
  UiTextarea,
} from '@/components/ui'
import { taskDeliveryState } from '@/lib/task-tracker/delivery'
import { isTerminalTrackerStatus } from '@/lib/task-tracker/status'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import {
  computerStatusLabel,
  type ConnectedComputer,
  type UnresolvedDeliveryTarget,
} from './useServerWorkControls'

const props = defineProps<{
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
  unresolvedTargets: UnresolvedDeliveryTarget[]
  reconciling: boolean
  reconcileError: string | null
  reconcileNotice: string | null
}>()

const emit = defineEmits<{
  (e: 'update:selectedConnectionId', value: string): void
  (e: 'refreshComputers'): void
  (e: 'startDelivery'): void
  (e: 'reconcile', payload: { target: UnresolvedDeliveryTarget; confirmedStopped: boolean; outcomeNote: string }): void
}>()

const confirmedStopped = ref(false)
const outcomeNote = ref('')
const primaryUnresolved = computed(() => props.unresolvedTargets[0] ?? null)
const targetIdentity = () =>
  JSON.stringify([
    props.task.project_id,
    props.task.key,
    primaryUnresolved.value?.connection_id ?? '',
    primaryUnresolved.value?.handoff_id ?? '',
    primaryUnresolved.value?.invocation_id ?? '',
  ])
let currentIdentity = targetIdentity()

onBeforeUpdate(() => {
  const nextIdentity = targetIdentity()
  if (nextIdentity !== currentIdentity) {
    currentIdentity = nextIdentity
    confirmedStopped.value = false
    outcomeNote.value = ''
  }
})

const delivery = computed(() => taskDeliveryState(props.task))
const terminal = computed(() => isTerminalTrackerStatus(props.task.status))
const deliveryActive = computed(
  () => delivery.value?.status === 'queued' || delivery.value?.status === 'running',
)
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
    !props.reconciling &&
    Boolean(selectedComputer.value && selectedComputer.value.status === 'authorized'),
)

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
      !props.startingDelivery,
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
        :disabled="computersLoading || startingDelivery || reconciling"
        @click="$emit('refreshComputers')"
      >
        {{ computersLoading ? 'Refreshing computers…' : 'Refresh computers' }}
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

      <div class="flex items-center justify-end">
        <UiButton
          variant="primary"
          size="sm"
          data-start-delivery
          :loading="startingDelivery"
          :disabled="!canStartDelivery"
          @click="$emit('startDelivery')"
        >
          Start delivery
        </UiButton>
      </div>
    </div>

    <p
      v-else-if="deliveryActive"
      class="text-xs text-fg-muted"
    >
      Connected delivery is currently {{ delivery?.status }}.
    </p>
    <p
      v-else
      class="text-xs text-fg-muted"
    >
      Completed or closed tasks cannot start connected delivery.
    </p>
  </section>
</template>
