<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'

import {
  UiButton, UiCallout, UiCheckbox, UiConfirmDialog, UiFormField, UiInput, UiSidePanel,
} from '@/components/ui'
import { configureBackups, type BackupStatus } from '@/lib/backups'
import { ApiError, formatApiError } from '@/lib/client'

const props = defineProps<{ status: BackupStatus }>()
const emit = defineEmits<{
  saved: [status: BackupStatus]
  denied: []
}>()

const open = ref(false)
const enabled = ref(props.status.enabled)
const interval = ref<number | string | null>(props.status.interval_hours)
const keep = ref<number | string | null>(props.status.keep_last)
const patch = computed(() => ({
  ...(enabled.value !== props.status.enabled ? { enabled: enabled.value } : {}),
  ...(Number(interval.value) !== props.status.interval_hours ? { interval_hours: Number(interval.value) } : {}),
  ...(Number(keep.value) !== props.status.keep_last ? { keep_last: Number(keep.value) } : {}),
}))
const dirty = computed(() => Object.keys(patch.value).length > 0)
const saving = ref(false)
const saved = ref(false)
const error = ref('')
const discard = ref(false)
const form = ref<HTMLFormElement>()
let resolveDiscard: ((leave: boolean) => void) | undefined
let disposed = false

function valid(value: unknown, max: number) {
  return Number.isInteger(Number(value)) && Number(value) >= 1 && Number(value) <= max
}
const validInterval = computed(() => valid(interval.value, 168))
const validKeep = computed(() => valid(keep.value, 365))

function edited() {
  saved.value = false
  error.value = ''
}

function show() {
  if (open.value) return
  enabled.value = props.status.enabled
  interval.value = props.status.interval_hours
  keep.value = props.status.keep_last
  edited()
  open.value = true
}

async function save(event: SubmitEvent) {
  if (saving.value || discard.value || !dirty.value || !validInterval.value || !validKeep.value) return
  const action = event.submitter ?? document.activeElement
  saving.value = true
  edited()
  try {
    const result = await configureBackups(patch.value)
    if (disposed) return
    enabled.value = result.enabled
    interval.value = result.interval_hours
    keep.value = result.keep_last
    saved.value = true
    emit('saved', result)
  } catch (err) {
    if (disposed) return
    if (err instanceof ApiError && [401, 403].includes(err.status)) emit('denied')
    else error.value = formatApiError(err, 'Could not save backup settings.')
  } finally {
    saving.value = false
  }
  await nextTick()
  if (!action?.isConnected || !form.value) return
  const panel = form.value.closest('[role="dialog"]')
  if ([document.body, panel, action].includes(document.activeElement)) {
    const target = saved.value ? form.value.querySelector('input') : action
    if (target instanceof HTMLElement) target.focus({ preventScroll: true })
  }
}

function requestClose(): boolean | Promise<boolean> {
  if (!open.value) return true
  if (saving.value || discard.value) return false
  if (!dirty.value) {
    open.value = false
    return true
  }
  discard.value = true
  return new Promise(resolve => { resolveDiscard = resolve })
}

function finishDiscard(leave: boolean) {
  discard.value = false
  resolveDiscard?.(leave)
  resolveDiscard = undefined
  if (leave) open.value = false
}

function beforeUnload(event: BeforeUnloadEvent) {
  if (open.value && (saving.value || dirty.value)) {
    event.preventDefault()
    event.returnValue = ''
  }
}
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => {
  disposed = true
  resolveDiscard?.(false)
  window.removeEventListener('beforeunload', beforeUnload)
})
defineExpose({ requestClose, show, open })
</script>

<template>
  <UiSidePanel
    :model-value="open"
    title="Backup settings"
    description="Changes apply to this installation and all its projects."
    @close="requestClose"
  >
    <form
      id="backup-policy"
      ref="form"
      class="grid gap-5"
      novalidate
      @submit.prevent="save"
      @input="edited"
    >
      <UiCheckbox
        v-model="enabled"
        :disabled="saving"
        label="Enable automatic encrypted backups"
        description="Changes take effect when you save."
      />
      <p
        v-if="!enabled"
        class="text-fg-muted"
      >
        You can still back up manually when the destination is available.
      </p>
      <UiCallout
        v-if="!status.ready"
        tone="warning"
      >
        {{ status.enabled ? 'You can pause automatic backups by switching them off without changing other settings.' : 'Check the backup destination before changing settings.' }}
      </UiCallout>
      <UiFormField
        label="Backup interval (hours)"
        help="Every 1–168 hours while the local service is running."
        :error="validInterval ? null : 'Enter a whole number of 1–168 hours.'"
        required
      >
        <UiInput
          v-model="interval"
          type="number"
          min="1"
          max="168"
          :disabled="saving"
        />
      </UiFormField>
      <UiFormField
        label="Successful automatic backups to keep"
        help="Keep 1–365 scheduled backups. Manual backups stay separate."
        :error="validKeep ? null : 'Enter a whole number from 1 to 365.'"
        required
      >
        <UiInput
          v-model="keep"
          type="number"
          min="1"
          max="365"
          :disabled="saving"
        />
      </UiFormField>
    </form>
    <template #footer>
      <div class="w-full min-h-[1.5em]">
        <UiCallout
          v-if="error"
          class="max-h-[25dvh] overflow-y-auto"
          tone="danger"
          role="alert"
        >
          {{ error }}
        </UiCallout>
        <p
          v-else-if="saving || saved"
          role="status"
          class="text-sm text-fg-muted"
        >
          {{ saving ? 'Saving backup settings…' : 'Backup settings saved.' }}
        </p>
      </div>
      <UiButton
        variant="ghost"
        :disabled="saving"
        @click="requestClose"
      >
        {{ saved ? 'Done' : 'Cancel' }}
      </UiButton>
      <UiButton
        variant="primary"
        type="submit"
        form="backup-policy"
        :loading="saving"
        :disabled="!dirty || !validInterval || !validKeep"
      >
        Save backup settings
      </UiButton>
    </template>
  </UiSidePanel>
  <UiConfirmDialog
    :model-value="discard"
    title="Discard changes?"
    description="Your current backup schedule will stay the same."
    confirm-label="Discard changes"
    cancel-label="Keep editing"
    tone="danger"
    @update:model-value="finishDiscard(false)"
    @confirm="finishDiscard(true)"
  />
</template>

<style scoped>
:global(.ui-sidepanel:has(#backup-policy):focus-visible) {
  outline: 2px solid var(--focus);
  outline-offset: -3px;
}
</style>
