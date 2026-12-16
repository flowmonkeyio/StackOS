<script setup lang="ts">
import { computed } from 'vue'
import MessagingList, { type MessagingRecord } from './MessagingList.vue'
import { channelKindLabel, surfaceAudienceLabel, surfaceIntentSummary, surfaceTitle, sensitivityMeta } from './formatters'
import type { CommunicationSurface, MessageTone } from './types'

const props = defineProps<{
  channels: CommunicationSurface[]
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
}>()
defineEmits<{ refresh: [] }>()
const records = computed<MessagingRecord[]>(() => props.channels.map(row => ({
  id: row.surface_ref,
  name: surfaceTitle(row),
  key: row.surface_ref,
  provider: row.provider_key,
  enabled: row.send_enabled,
  status: row.send_enabled ? 'Send on' : 'Send off',
  second: surfaceAudienceLabel(row),
  third: sensitivityMeta(row).label,
  summary: surfaceIntentSummary(row),
  details: { Type: channelKindLabel(row), 'Channel reference': row.channel_ref, Guidance: sensitivityMeta(row).hint },
})))
</script>

<template>
  <MessagingList
    title="Channels"
    description="Review who can see each conversation and what agents may share there."
    :columns="['Channel', 'Audience', 'Sensitivity']"
    :records="records"
    :loaded="loaded"
    :loading="loading"
    :message="message"
    empty-title="No channels yet"
    empty-description="Channels appear when a bot sees a conversation or an agent registers a channel."
    @refresh="$emit('refresh')"
  />
</template>
