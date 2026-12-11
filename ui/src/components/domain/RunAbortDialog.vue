<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { UiCallout, UiConfirmDialog } from '@/components/ui'
import { useRunAbort } from '@/composables/useRunAbort'

const { selected, open, pending, error, outcome, abort, close } = useRunAbort()
const busyConfirmLabel = ref<string | null>(null)
const activeConfirmLabel = computed(() =>
  outcome.value ? 'Done' : error.value ? 'Retry abort' : 'Abort run',
)
const confirmLabel = computed(() =>
  pending.value && busyConfirmLabel.value ? busyConfirmLabel.value : activeConfirmLabel.value,
)
const description = computed(() => `${selected.value?.title ?? ''}. ${selected.value?.automated
  ? 'Stops only StackOS-owned automated invocations. External agent sessions stay open.'
  : 'Changes run status only. Your external agent session stays open.'} Completed work is kept. Future schedules stay enabled.`)

async function handleConfirm(): Promise<void> {
  if (outcome.value) {
    close()
    return
  }
  if (pending.value) return
  busyConfirmLabel.value = activeConfirmLabel.value
  try {
    await abort()
  } finally {
    busyConfirmLabel.value = null
  }
}

onBeforeUnmount(() => {
  busyConfirmLabel.value = null
  close()
})
</script>

<template>
  <UiConfirmDialog
    :model-value="open"
    :title="outcome ? 'Run aborted' : 'Abort run?'"
    :description="description"
    :confirm-label="confirmLabel"
    :loading="pending"
    tone="danger"
    @update:model-value="!$event && close()"
    @confirm="handleConfirm"
  >
    <UiCallout
      v-if="error"
      tone="danger"
      title="Stop not confirmed"
    >
      {{ error }}
    </UiCallout>
    <p
      v-if="outcome"
      role="status"
      class="text-sm text-fg-default"
    >
      {{ outcome }}
    </p>
  </UiConfirmDialog>
</template>
