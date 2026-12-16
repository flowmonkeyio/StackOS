<script setup lang="ts">
import { computed, useId } from 'vue'

import { UiCallout, UiIcon, UiRadioGroup } from '@/components/ui'

import AccountNameField from '@/views/accounts/AccountNameField.vue'
import ConnectionCredentialField from './ConnectionCredentialField.vue'
import type { AuthField, AuthMethod } from './types'

const props = defineProps<{
  authMethods: AuthMethod[]
  selectedMethodKey: string
  selectedMethod: AuthMethod | null
  displayNameValue: string
  fields: AuthField[]
  inputType: (field: AuthField) => 'text' | 'url' | 'number' | 'email'
  isSecretField: (field: AuthField) => boolean
  hasFieldOptions: (field: AuthField) => boolean
  fieldOptions: (field: AuthField) => Array<{ value: string; label: string }>
  fieldValues: Record<string, string>
  fieldErrors: Record<string, string>
  editing: boolean
  secretPresent: Record<string, boolean>
  methodDescription?: (method: AuthMethod) => string
  showSelectedMethodDescription?: boolean
  showEditingMethodHint?: boolean
}>()

defineEmits<{
  (event: 'select-method', value: string | number | null): void
  (event: 'update:display-name', value: string | number | null): void
  (event: 'update:field', update: { fieldKey: string; value: string | number | null }): void
}>()

const authMethodLegendId = useId()

const authMethodOptions = computed(() =>
  props.authMethods.map((method) => ({
    value: method.key,
    label: method.label,
    description: props.methodDescription?.(method) ?? method.description ?? methodAudience(method),
  })),
)

function methodAudience(method: AuthMethod): string {
  if (method.config?.native_authorization && method.config?.account_kind === 'user') {
    return 'The Telegram account owner who can complete its sign-in challenge.'
  }
  return method.interactive
    ? 'Operators who can authorize a provider account in this browser.'
    : 'Operators who hold a credential for the account they want to connect.'
}

function methodLifecycle(method: AuthMethod): string {
  if (method.config?.native_authorization && method.config?.account_kind === 'user') {
    return 'StackOS saves this Account. Its owner can explicitly start local Telegram sign-in; a project agent controls the session separately.'
  }
  if (method.config?.native_authorization) {
    return 'StackOS saves this Account. A project-attached agent explicitly connects its Telegram session when needed.'
  }
  return method.interactive
    ? 'StackOS saves this Account, then starts the provider authorization flow.'
    : 'StackOS saves this Account locally, then tests the credential.'
}

function permissionVerificationGuidance(method: AuthMethod): string {
  const posture = method.permission_verification
  if (!posture) return 'This provider has not declared an additional verification posture.'
  if (posture.enforcement === 'provider_enforced') {
    return 'The provider enforces permissions; StackOS cannot verify them locally.'
  }
  if (posture.evidence_source === 'unavailable') {
    return 'StackOS cannot verify permissions locally, so actions that require verified permissions stay blocked.'
  }
  if (posture.evidence_source === 'oauth_response') {
    return 'StackOS records permission evidence returned during authorization.'
  }
  return 'StackOS verifies permission evidence when you test this connection.'
}
</script>

<template>
  <fieldset
    v-if="authMethods.length > 1 && !editing"
    class="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0"
  >
    <legend
      :id="authMethodLegendId"
      class="text-xs font-medium text-fg-default"
    >
      Authentication method
      <span
        class="text-danger"
        aria-hidden="true"
      >*</span>
    </legend>
    <UiRadioGroup
      name="connection-auth-method"
      class="methods"
      variant="card"
      :model-value="selectedMethodKey || null"
      :options="authMethodOptions"
      :aria-labelledby="authMethodLegendId"
      @update:model-value="$emit('select-method', $event)"
    />
  </fieldset>
  <div
    v-else-if="selectedMethod"
    class="flex flex-wrap items-center gap-2 text-[13px]"
  >
    <UiIcon
      :name="editing ? 'lock' : 'key'"
      class="size-4 shrink-0"
      aria-hidden="true"
    />
    <strong>{{ selectedMethod.label }}</strong>
  </div>

  <UiCallout
    v-if="authMethods.length > 1 && !selectedMethod"
    tone="info"
    density="compact"
  >
    Choose an authentication method to review its setup and continue.
  </UiCallout>

  <template v-if="selectedMethod">
    <p
      v-if="editing && showEditingMethodHint !== false"
      class="text-[13px] text-fg-muted"
    >
      Authentication method is locked to {{ selectedMethod.label }}. To switch methods, create and test
      another Account. Move each project and bot to the new Account before revoking this one.
    </p>

    <slot name="before-account-fields" />

    <AccountNameField
      :model-value="displayNameValue"
      :error="fieldErrors.display_name"
      @update:model-value="$emit('update:display-name', $event)"
    />

    <div
      v-if="fields.length"
      class="fields"
    >
      <ConnectionCredentialField
        v-for="field in fields"
        :key="field.key"
        :class="{ 'col-span-full': fields.length === 1 || field.type === 'textarea' || (field.options?.length ?? 0) > 3 }"
        :field="field"
        :model-value="fieldValues[field.key] ?? ''"
        :input-type="inputType(field)"
        :secret="isSecretField(field)"
        :select="hasFieldOptions(field)"
        :options="fieldOptions(field)"
        :error="fieldErrors[field.key]"
        :editing="editing"
        :secret-present="secretPresent[field.key] ?? false"
        @update:model-value="$emit('update:field', { fieldKey: field.key, value: $event })"
      />
    </div>
    <details
      v-if="showSelectedMethodDescription !== false"
      class="text-[13px] leading-relaxed text-fg-muted"
    >
      <summary class="focus-ring min-h-7 w-fit cursor-pointer font-medium text-fg-default">
        How this method works
      </summary>
      <p v-if="selectedMethod.description">
        {{ selectedMethod.description }}
      </p>
      <p>{{ methodAudience(selectedMethod) }}</p>
      <p>{{ methodLifecycle(selectedMethod) }}</p>
      <p>{{ permissionVerificationGuidance(selectedMethod) }}</p>
    </details>
  </template>
</template>

<style scoped>
.fields, .methods { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
@media (min-width: 600px) {
  .fields, .methods { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
