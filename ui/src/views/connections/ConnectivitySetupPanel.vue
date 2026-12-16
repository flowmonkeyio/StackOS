<script setup lang="ts">
import { UiButton, UiCallout, UiFormField, UiInput, UiRadioGroup, UiSidePanel } from '@/components/ui'

import type { IngressForm, MessageTone } from './types'

const props = defineProps<{
  modelValue: boolean
  form: IngressForm
  busyAction: string | null
  message: { tone: MessageTone; text: string } | null
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'update:form', value: IngressForm): void
  (e: 'save'): void
}>()

function patch(part: Partial<IngressForm>): void {
  emit('update:form', { ...props.form, ...part })
}

const driverOptions = [
  {
    value: 'public-url',
    label: 'Public URL',
    description: 'A deployed HTTPS address that configured webhook providers can reach directly.',
  },
  {
    value: 'local-tunnel',
    label: 'Local tunnel',
    description: 'Auto-discover a development tunnel (e.g. ngrok) running on this machine.',
  },
]
</script>

<template>
  <UiSidePanel
    :model-value="modelValue"
    title="Set up connectivity"
    description="Choose how webhook providers reach this project. Telegram uses its Account session."
    size="wide"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <form
      id="endpoint-settings"
      novalidate
      @submit.prevent="emit('save')"
    >
      <fieldset
        :disabled="!!busyAction"
        class="grid min-w-0 gap-5"
      >
        <UiFormField label="How should providers reach your bots?">
          <template #default="{ describedBy }">
            <UiRadioGroup
              name="ingress-driver"
              aria-label="How should providers reach your bots?"
              variant="card"
              :model-value="form.driver"
              :options="driverOptions"
              :aria-describedby="describedBy"
              @update:model-value="patch({ driver: $event as IngressForm['driver'] })"
            />
          </template>
        </UiFormField>

        <UiFormField
          v-if="form.driver === 'public-url'"
          label="Public address"
          help="The base HTTPS URL of this StackOS instance. Each bot gets its own path underneath it."
          required
        >
          <template #default="{ id, describedBy, invalid }">
            <UiInput
              :id="id"
              :model-value="form.public_base_url"
              :aria-describedby="describedBy"
              :invalid="invalid"
              type="url"
              placeholder="https://stackos.example.com"
              @update:model-value="patch({ public_base_url: String($event ?? '') })"
            />
          </template>
        </UiFormField>

        <UiFormField
          v-else
          label="Tunnel discovery URL"
          help="The local API your tunnel exposes so StackOS can read its current public address (ngrok default shown)."
        >
          <template #default="{ id, describedBy, invalid }">
            <UiInput
              :id="id"
              :model-value="form.discovery_url"
              :aria-describedby="describedBy"
              :invalid="invalid"
              type="url"
              placeholder="http://127.0.0.1:4040/api/endpoints"
              @update:model-value="patch({ discovery_url: String($event ?? '') })"
            />
          </template>
        </UiFormField>

        <UiCallout
          tone="info"
          density="compact"
        >
          After saving, use <strong>Refresh routes</strong> to get each required provider URL. Copy
          any manual setup URL into that provider’s console. Signing secrets stay daemon-side.
        </UiCallout>
      </fieldset>
    </form>

    <template #footer>
      <UiCallout
        v-if="message"
        :tone="message.tone"
        density="compact"
        class="max-h-[20dvh] min-w-0 basis-full overflow-y-auto"
      >
        {{ message.text }}
      </UiCallout>
      <UiButton
        variant="ghost"
        :disabled="!!busyAction"
        @click="emit('update:modelValue', false)"
      >
        Cancel
      </UiButton>
      <UiButton
        variant="primary"
        type="submit"
        form="endpoint-settings"
        :disabled="!!busyAction"
        icon-left="save"
        :loading="busyAction === 'ingress:configure'"
        @click.prevent="emit('save')"
      >
        Save
      </UiButton>
    </template>
  </UiSidePanel>
</template>
