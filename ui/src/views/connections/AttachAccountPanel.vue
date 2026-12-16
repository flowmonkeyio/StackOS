<script setup lang="ts">
import { computed } from 'vue'

import { UiButton, UiCallout, UiEmptyState, UiRadioGroup } from '@/components/ui'
import type { ConnectionRow } from './types'
import type { ConnectionCredentials } from './useConnectionCredentials'
import { accountLabel, methodLabel, providerLabel } from './formatters'

const props = defineProps<{ connections: ConnectionCredentials; accounts: ConnectionRow[] }>()
defineEmits<{ clear: [] }>()
const state = props.connections
const message = computed(() => state.connectionMessages[state.selectedAccountRef])
const options = computed(() => props.accounts.map(row => {
  const provider = state.providerByKey.get(row.provider_key)
  const identity = accountLabel(row)
  return {
    label: row.display_name,
    value: row.credential_ref,
    description: [
      provider?.name ?? providerLabel(row.provider_key),
      provider ? methodLabel(provider, row.auth_method_key) : row.auth_method_key,
      identity === '-' || identity === row.display_name ? null : identity,
      row.credential_ref,
    ].filter(Boolean).join(' · '),
  }
}))
</script>

<template>
  <div class="grid gap-4">
    <UiCallout
      v-if="message"
      :tone="message.tone"
      density="compact"
    >
      {{ message.text }}
    </UiCallout>
    <UiEmptyState
      v-if="!state.availableAccounts.length"
      title="No eligible Accounts"
      description="All available Accounts are already attached, or this service has no Accounts yet."
      icon="plus"
    />
    <UiEmptyState
      v-else-if="!options.length"
      title="No Accounts match your search"
      description="Try a different account name or service."
      icon="search"
    >
      <template #actions>
        <UiButton @click="$emit('clear')">
          Clear search
        </UiButton>
      </template>
    </UiEmptyState>
    <template v-else>
      <h3 class="font-medium">
        Accounts not yet attached
      </h3>
      <UiRadioGroup
        name="available-account"
        aria-label="Accounts not yet attached"
        :model-value="state.selectedAccountRef"
        :options="options"
        :disabled="!!state.busyAction"
        variant="card"
        @update:model-value="state.selectAccount(String($event))"
      />
    </template>
  </div>
</template>
