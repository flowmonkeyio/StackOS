<script setup lang="ts">
import { computed, ref } from 'vue'
import { UiButton, UiCallout } from '@/components/ui'
import RunAbortAction from '@/components/domain/RunAbortAction.vue'
import { taskRunAbortTarget } from '@/composables/useRunAbort'
import type { TrackerTask } from '@/lib/task-tracker/types'

interface TaskContentFooterState {
  readonly saving: boolean
  readonly refreshing: boolean
  readonly error: string | null
  readonly notice: string | null
  readonly conflict: boolean
  readonly locked: boolean
  readonly canSave: boolean
  readonly descriptionChanged: boolean
  readonly additionalInput: string
  readonly pendingIntent: { readonly description?: string; readonly additional_input?: string } | null
}

const props = withDefaults(
  defineProps<{
    task: TrackerTask | null
    content: TaskContentFooterState
    readOnly?: boolean
    catalogueMode?: boolean
    loading?: boolean
    ticketKey?: string
    hasSelectedResult?: boolean
    canEdit?: boolean
  }>(),
  {
    readOnly: false,
    catalogueMode: false,
    loading: false,
    ticketKey: '',
    hasSelectedResult: false,
    canEdit: false,
  },
)

defineEmits<{
  (e: 'refreshLatest'): void
  (e: 'retry'): void
  (e: 'close'): void
  (e: 'save'): void
}>()

const feedback = ref<HTMLElement | null>(null)

const saveLabel = computed(() => {
  const { pendingIntent, saving, descriptionChanged, additionalInput } = props.content
  if (pendingIntent && !saving) return 'Retry save'
  const hasDescription = pendingIntent ? Object.hasOwn(pendingIntent, 'description') : descriptionChanged
  const hasInput = pendingIntent ? Boolean(pendingIntent.additional_input) : Boolean(additionalInput.trim())
  if (hasDescription && hasInput) return 'Save description and input'
  return hasDescription ? 'Save description' : 'Add input'
})

const feedbackMessage = computed(() =>
  props.content.saving
    ? props.content.error || 'Saving…'
    : props.content.refreshing
      ? 'Loading latest content…'
      : props.content.error || props.content.notice,
)

function focusFeedback(): void {
  feedback.value?.focus({ preventScroll: true })
}

defineExpose({ focusFeedback })
</script>

<template>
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
        @click="$emit('refreshLatest')"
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
  <slot name="back" />
  <p
    v-if="!ticketKey && !hasSelectedResult"
    class="mr-auto text-xs text-fg-muted"
  >
    Status is managed by agents.
  </p>
  <RunAbortAction
    v-if="!readOnly && !ticketKey && !hasSelectedResult && !content.locked"
    :target="taskRunAbortTarget(task)"
    placement="top-end"
    @refresh="$emit('retry')"
  />
  <UiButton
    v-if="readOnly || (catalogueMode && !ticketKey && !hasSelectedResult)"
    variant="secondary"
    size="sm"
    :loading="loading"
    :disabled="content.saving"
    @click="$emit('retry')"
  >
    Refresh
  </UiButton>
  <UiButton
    variant="secondary"
    size="sm"
    @click="$emit('close')"
  >
    Close
  </UiButton>
  <UiButton
    v-if="!readOnly && !ticketKey && !hasSelectedResult && task && canEdit"
    size="sm"
    :disabled="!content.canSave"
    :loading="content.saving"
    @click="$emit('save')"
  >
    {{ saveLabel }}
  </UiButton>
</template>
