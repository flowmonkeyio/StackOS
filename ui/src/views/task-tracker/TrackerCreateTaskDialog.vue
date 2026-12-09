<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import {
  UiButton,
  UiCallout,
  UiCheckbox,
  UiDialog,
  UiFormField,
  UiInput,
  UiSelect,
  UiTextarea,
} from '@/components/ui'
import { taskPriorities, type TaskPriority } from './taskPriority'
import type { CreateManualTaskDraft } from './useServerWorkControls'

const props = defineProps<{
  modelValue: boolean
  pending: boolean
  error: string | null
  uncertain: boolean
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'submit', draft: CreateManualTaskDraft): void
  (e: 'refreshUncertain', taskKey: string): void
}>()

const key = ref('')
const title = ref('')
const goal = ref('')
const description = ref('')
const priority = ref<TaskPriority>('p2')
const createDefaultTicket = ref(false)
const submitted = ref(false)
let wasOpen = props.modelValue

const priorityOptions = taskPriorities.map((value) => ({
  value,
  label: value.toUpperCase(),
}))

function resetDraft(): void {
  key.value = ''
  title.value = ''
  goal.value = ''
  description.value = ''
  priority.value = 'p2'
  createDefaultTicket.value = false
  submitted.value = false
}

onBeforeUpdate(() => {
  if (props.modelValue && !wasOpen) resetDraft()
  wasOpen = props.modelValue
})

const titleError = computed(() =>
  submitted.value && !title.value.trim() ? 'Enter a task title.' : undefined,
)
const keyError = computed(() =>
  submitted.value && !key.value.trim() ? 'Enter a unique task key.' : undefined,
)

function requestClose(): void {
  if (props.pending) return
  emit('update:modelValue', false)
}

function submit(): void {
  if (props.pending || props.uncertain) return
  submitted.value = true
  if (titleError.value || keyError.value) return
  emit('submit', {
    key: key.value.trim(),
    title: title.value.trim(),
    goal: goal.value.trim(),
    description: description.value.trim(),
    priority_key: priority.value,
    create_default_ticket: createDefaultTicket.value,
  })
}
</script>

<template>
  <UiDialog
    :model-value="modelValue"
    title="New task"
    description="Create a manual task on the server board."
    size="md"
    layout="detail"
    scroll-body
    @update:model-value="!$event && requestClose()"
  >
    <form
      id="tracker-create-task-form"
      class="space-y-4"
      novalidate
      @submit.prevent="submit"
    >
      <UiCallout
        v-if="error"
        :tone="uncertain ? 'warning' : 'danger'"
        :title="uncertain ? 'Refresh required' : 'Could not create task'"
      >
        {{ error }}
        <UiButton
          v-if="uncertain"
          size="sm"
          variant="secondary"
          :disabled="pending"
          @click="$emit('refreshUncertain', key.trim())"
        >
          Refresh board
        </UiButton>
      </UiCallout>

      <UiFormField
        label="Title"
        input-id="create-task-title"
        required
        :error="titleError"
      >
        <UiInput
          id="create-task-title"
          v-model="title"
          maxlength="500"
          placeholder="Short summary of the work"
          :disabled="pending || uncertain"
        />
      </UiFormField>

      <UiFormField
        label="Task key"
        input-id="create-task-key"
        required
        :error="keyError"
        help="Stable unique key for this project, for example invoice-export."
      >
        <UiInput
          id="create-task-key"
          v-model="key"
          class="font-mono"
          maxlength="180"
          placeholder="manual-task-key"
          :disabled="pending || uncertain"
        />
      </UiFormField>

      <UiFormField
        label="Priority"
        input-id="create-task-priority"
      >
        <UiSelect
          id="create-task-priority"
          :model-value="priority"
          :options="priorityOptions"
          :disabled="pending || uncertain"
          @update:model-value="priority = String($event) as TaskPriority"
        />
      </UiFormField>

      <UiFormField
        label="Goal"
        input-id="create-task-goal"
      >
        <UiTextarea
          id="create-task-goal"
          v-model="goal"
          :rows="2"
          resize="none"
          placeholder="Expected outcome or intent"
          :disabled="pending || uncertain"
        />
      </UiFormField>

      <UiFormField
        label="Description"
        input-id="create-task-description"
      >
        <UiTextarea
          id="create-task-description"
          v-model="description"
          :rows="4"
          resize="none"
          :maxlength="20000"
          placeholder="Scope, acceptance details, or notes"
          :disabled="pending || uncertain"
        />
      </UiFormField>

      <UiCheckbox
        v-model="createDefaultTicket"
        label="Create a default ticket for this task"
        :disabled="pending || uncertain"
      />
    </form>

    <template #footer>
      <UiButton
        variant="ghost"
        size="sm"
        :disabled="pending"
        @click="requestClose"
      >
        Cancel
      </UiButton>
      <UiButton
        type="submit"
        form="tracker-create-task-form"
        variant="primary"
        size="sm"
        :loading="pending"
        :disabled="uncertain"
      >
        Create task
      </UiButton>
    </template>
  </UiDialog>
</template>
