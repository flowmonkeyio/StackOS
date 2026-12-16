<script setup lang="ts">
import { computed } from 'vue'
import MessagingList, { type MessagingRecord } from './MessagingList.vue'
import { routeFieldSummary, routePurpose } from './formatters'
import type { CommunicationRoute, MessageTone } from './types'

const props = defineProps<{
  routes: CommunicationRoute[]
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
}>()
defineEmits<{ refresh: [] }>()
const records = computed<MessagingRecord[]>(() => props.routes.map(row => ({
  id: row.route_ref,
  name: row.key,
  key: row.route_ref,
  enabled: row.enabled,
  second: (row.source_surface_refs.join(', ') || '—') + ' → ' + (row.target_refs.join(', ') || '—'),
  third: routeFieldSummary(row),
  summary: routePurpose(row),
  approval: row.requires_approval ? 'Approval required' : 'No approval required',
  details: { 'Source channels': row.source_surface_refs.join(', '), Destinations: row.target_refs.join(', '), 'Allowed profiles': row.allowed_profile_refs?.join(', ') ?? '' },
})))
</script>

<template>
  <MessagingList
    title="Handoff rules"
    description="Review which messages can move between channels and when approval is required."
    :columns="['Rule', 'From and to', 'Allowed content']"
    :records="records"
    :loaded="loaded"
    :loading="loading"
    :message="message"
    empty-title="No handoff rules"
    empty-description="An agent can define a handoff rule between a channel and a destination."
    @refresh="$emit('refresh')"
  />
</template>
