<script setup lang="ts">
import { computed, onBeforeUnmount } from 'vue'
import { UiCallout, UiConfirmDialog } from '@/components/ui'
import { useRunAbort } from '@/composables/useRunAbort'

defineProps<{ refreshing?: boolean }>()
const { selected, open, pending, error, outcome, retryStop, abort, close, retire } = useRunAbort()
const description = computed(() => `${selected.value?.title ?? ''}. ${selected.value?.automated
  ? 'Stops only StackOS-owned automated invocations. External agent sessions stay open.'
  : 'Changes run status only. Your external agent session stays open.'} ${selected.value?.status === 'failed'
  ? 'Failure details are kept.' : 'Completed work is kept.'} Future schedules stay enabled.`)
onBeforeUnmount(() => retire())
</script>

<template>
  <UiConfirmDialog
    :model-value="open"
    :title="outcome || retryStop ? 'Run aborted' : 'Abort run?'"
    :description="outcome || retryStop ? selected?.title : description"
    :confirm-label="outcome ? 'Done' : pending ? 'Aborting…' : error ? 'Retry abort' : 'Abort run'"
    :hide-cancel="Boolean(outcome)"
    :cancel-label="retryStop ? 'Close' : 'Cancel'"
    :loading="pending || (refreshing && !!error)"
    :tone="outcome ? 'primary' : 'danger'"
    @update:model-value="!$event && close()"
    @confirm="outcome ? close() : abort()"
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
