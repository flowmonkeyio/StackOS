<script setup lang="ts">
import { computed } from 'vue'
import MessagingList, { type MessagingRecord } from './MessagingList.vue'
import { targetPolicySummary, targetTitle } from './formatters'
import type { CommunicationTarget, MessageTone } from './types'

const props = defineProps<{
  destinations: CommunicationTarget[]
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
}>()
defineEmits<{ refresh: [] }>()
const records = computed<MessagingRecord[]>(() => props.destinations.map(row => ({
  id: row.target_ref,
  name: targetTitle(row),
  key: row.key,
  provider: row.provider_key,
  enabled: row.enabled,
  second: row.surface_ref,
  third: targetPolicySummary(row),
  details: { 'Destination reference': row.target_ref, Action: row.action_ref || 'No action bound yet', Profile: row.profile_ref ?? '' },
})))
</script>

<template>
  <MessagingList
    title="Destinations"
    description="Named places agents can send approved messages."
    :columns="['Destination', 'Channel', 'Send policy']"
    :records="records"
    :loaded="loaded"
    :loading="loading"
    :message="message"
    empty-title="No destinations yet"
    empty-description="Destinations appear when a channel is registered for delivery."
    @refresh="$emit('refresh')"
  />
</template>
