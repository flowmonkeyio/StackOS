<script setup lang="ts">
import { computed } from 'vue'
import {
  UiBadge,
  UiButton,
  UiCallout,
  UiFormField,
  UiSectionHeader,
  UiTextarea,
} from '@/components/ui'
import MarkdownView from '@/components/MarkdownView.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { formatDateTime } from '@/lib/stackos/json'
import type { TrackerTask, TrackerTicket } from '@/lib/task-tracker/types'
import { isGraphBlockedTicket } from './viewModel'

const props = withDefaults(
  defineProps<{
    task: TrackerTask
    tickets: TrackerTicket[]
    completedCount: number
    readOnly?: boolean
    canEdit?: boolean
    editing: boolean
    locked: boolean
    description: string
    additionalInput: string
    latestDescription: string | null
  }>(),
  {
    readOnly: false,
    canEdit: false,
  },
)

defineEmits<{
  (e: 'beginEdit'): void
  (e: 'cancelEdit'): void
  (e: 'update:description', value: string): void
  (e: 'update:additionalInput', value: string): void
  (e: 'openTicket', ticket: TrackerTicket): void
}>()

const operatorInputs = computed(() => {
  const items = props.task.context_json?.operator_inputs
  if (!Array.isArray(items)) return []
  return items.filter(
    (item): item is { id: string; text: string; created_at: string; actor: string } =>
      item && typeof item === 'object' && typeof item.id === 'string'
      && typeof item.text === 'string' && typeof item.created_at === 'string',
  )
})

const followups = computed(() => {
  const items = props.task.context_json?.followups
  if (!Array.isArray(items)) return []
  return items
    .filter(
      (item): item is { text: string; source_ticket_key: string; source_attempt: number; created_at: string } =>
        item && typeof item === 'object' && typeof item.text === 'string' && item.text.trim().length > 0
        && typeof item.source_ticket_key === 'string' && item.source_ticket_key.length > 0
        && Number.isInteger(item.source_attempt) && item.source_attempt > 0 && typeof item.created_at === 'string',
    )
    .map((item) => ({ ...item, ticket: props.tickets.find((ticket) => ticket.key === item.source_ticket_key) }))
})
</script>

<template>
  <section
    v-if="readOnly"
    class="space-y-2 border-t border-subtle pt-4"
  >
    <h3 class="t-h3 text-fg-strong">
      Goal
    </h3>
    <p class="whitespace-pre-wrap break-words text-sm leading-5 text-fg-default">
      {{ task.goal || 'No goal yet.' }}
    </p>
  </section>
  <section class="space-y-2 border-t border-subtle pt-4">
    <div class="flex items-center justify-between gap-3">
      <h3 class="t-h3 text-fg-strong">
        Description
      </h3>
      <UiButton
        v-if="!readOnly && canEdit && !editing"
        variant="secondary"
        size="sm"
        icon-left="edit"
        data-edit-content
        :disabled="locked"
        @click="$emit('beginEdit')"
      >
        Edit description
      </UiButton>
      <UiButton
        v-else-if="editing"
        variant="ghost"
        size="sm"
        :disabled="locked"
        @click="$emit('cancelEdit')"
      >
        Cancel edit
      </UiButton>
    </div>
    <UiFormField
      v-if="editing"
      label="Description"
      hide-label
      :dirty="description !== task.description"
    >
      <UiTextarea
        :model-value="description"
        data-description-editor
        resize="none"
        :rows="4"
        :maxlength="20000"
        :readonly="locked"
        @update:model-value="$emit('update:description', $event)"
      />
    </UiFormField>
    <p
      v-else
      class="whitespace-pre-wrap break-words text-sm leading-5 text-fg-default"
    >
      {{ task.description || 'No description yet.' }}
    </p>
    <UiCallout
      v-if="latestDescription !== null"
      tone="neutral"
      density="compact"
    >
      <p class="font-medium">
        Latest saved description
      </p>
      <p class="mt-1 whitespace-pre-wrap break-words">
        {{ latestDescription || 'No description.' }}
      </p>
    </UiCallout>
  </section>
  <section class="space-y-3 border-t border-subtle pt-4">
    <div class="flex items-center justify-between gap-3">
      <h3 class="t-h3 text-fg-strong">
        Tickets <span class="ml-2 text-xs font-normal text-fg-muted">{{ completedCount }} of {{ tickets.length }} complete</span>
      </h3>
      <slot name="tickets-action" />
    </div>
    <div
      v-if="tickets.length"
      class="overflow-hidden rounded-lg border border-subtle"
    >
      <div
        class="tracker-task-ticket-list focus-ring max-h-60 overflow-y-auto"
        role="region"
        aria-label="Task tickets"
        tabindex="0"
      >
        <component
          :is="readOnly ? 'div' : 'button'"
          v-for="row in tickets"
          :key="row.key"
          :type="readOnly ? undefined : 'button'"
          class="flex w-full items-center gap-3 border-b border-subtle px-3 text-left text-sm last:border-b-0"
          :class="readOnly ? 'min-h-10 py-2' : 'h-10 focus-ring hover:bg-bg-surface-alt'"
          @click="!readOnly && $emit('openTicket', row)"
        >
          <span class="shrink-0 font-mono text-xs text-fg-muted">{{ readOnly ? row.key : `#${row.id}` }}</span>
          <span
            class="min-w-0 flex-1 truncate text-fg-default"
            :title="row.title"
          >{{ row.title }}</span>
          <UiBadge
            v-if="isGraphBlockedTicket(row)"
            tone="warning"
          >
            Blocked
          </UiBadge>
          <StatusBadge
            class="shrink-0"
            domain="tracker"
            :status="row.status"
          />
        </component>
      </div>
    </div>
    <p
      v-else
      class="text-sm text-fg-muted"
    >
      No tickets yet.
    </p>
  </section>
  <section
    v-if="!readOnly && (canEdit || operatorInputs.length)"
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
      v-if="canEdit"
      label="Add context"
    >
      <UiTextarea
        :model-value="additionalInput"
        resize="none"
        :rows="3"
        :maxlength="20000"
        :readonly="locked"
        placeholder="Write a clarification or add a link…"
        @update:model-value="$emit('update:additionalInput', $event)"
      />
    </UiFormField>
  </section>
  <section
    v-if="!readOnly && followups.length"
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
</template>
