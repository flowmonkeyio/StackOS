<script setup lang="ts">
import { computed } from 'vue'
import { UiButton } from '@/components/ui'
import MessagingList, { type MessagingRecord } from './MessagingList.vue'
import { communicationProfileTitle, profileAudienceMeta, profilePrimaryProvider, slackFacet } from './formatters'
import type { CommunicationProfile, ConnectionRow, MessageTone } from './types'

const props = defineProps<{
  bots: CommunicationProfile[]
  slackConnections: ConnectionRow[]
  loading: boolean
  loaded: boolean
  credentialsLoaded: boolean
  message: { tone: MessageTone; text: string } | null
}>()
const emit = defineEmits<{
  'add-connection': [providerKey: string]
  'add-bot': [provider: string]
  'edit-bot': [profile: CommunicationProfile]
  services: []
  refresh: []
}>()
const hasSlack = computed(() => props.slackConnections.length > 0)
const records = computed<MessagingRecord[]>(() => props.bots.map(row => {
  const audience = profileAudienceMeta(row)
  const users = row.access_policy?.allowed_user_refs ?? []
  const provider = row.provider_facets?.['slack-bot'] ? 'slack-bot' : profilePrimaryProvider(row)
  return {
    id: row.profile_ref,
    name: communicationProfileTitle(row),
    key: row.key,
    provider,
    enabled: row.enabled,
    second: [
      audience.count + ' ' + (audience.count === 1 ? audience.label.slice(0, -1) : audience.label).toLowerCase(),
      users.length + (users.length === 1 ? ' user' : ' users'),
    ].join(' · '),
    third: provider === 'slack-bot'
      ? slackFacet(row).ingress_enabled === false ? 'Outbound only' : 'Inbound enabled'
      : 'Account session',
    summary: row.identity.purpose,
    repair: row.binding_status === 'repair-required'
      ? row.binding_issues.map(issue => issue.message).join(' ') || 'Choose a tested Account for this bot.'
      : undefined,
    details: {
      [audience.label]: (row.access_policy?.allowed_surface_refs ?? row.access_policy?.allowed_chat_refs ?? []).join(', '),
      Users: users.join(', '),
      Voice: row.identity.voice ?? '',
      'Profile reference': row.profile_ref,
    },
  }
}))
function edit(id: string) {
  const bot = props.bots.find(row => row.profile_ref === id)
  if (bot?.provider_facets?.['slack-bot']) emit('edit-bot', bot)
}
</script>

<template>
  <MessagingList
    title="Bots"
    description="Messaging identities, access and reply rules. Manage Telegram sessions in Services."
    :columns="['Bot', 'Access', 'Delivery']"
    :records="records"
    :loaded="loaded"
    :loading="loading"
    :message="message"
    :empty-title="credentialsLoaded && !hasSlack ? 'Connect Slack first' : 'No bots yet'"
    :empty-description="credentialsLoaded && !hasSlack ? 'Attach a verified Slack Account to create a bot.' : 'Set up a messaging identity for this project.'"
    @refresh="$emit('refresh')"
  >
    <template #actions>
      <UiButton
        icon-left="plus"
        size="sm"
        :disabled="!loaded || !credentialsLoaded || loading || !!message && message.tone !== 'success'"
        @click="hasSlack ? $emit('add-bot', 'slack-bot') : $emit('add-connection', 'slack-bot')"
      >
        {{ hasSlack ? 'Add Slack bot' : 'Connect Slack' }}
      </UiButton>
    </template>
    <template #action="{ row, open }">
      <UiButton
        v-if="row.provider === 'slack-bot'"
        size="sm"
        :disabled="!credentialsLoaded || loading"
        @click="edit(row.id)"
      >
        Configure
      </UiButton>
      <UiButton
        v-else
        size="sm"
        icon-right="chevron-right"
        :aria-label="'View ' + row.name"
        @click="open"
      >
        View
      </UiButton>
    </template>
    <template #detail="{ row, close }">
      <UiButton
        v-if="row.provider === 'slack-bot'"
        variant="primary"
        :disabled="!credentialsLoaded || loading"
        @click="edit(row.id)"
      >
        Configure
      </UiButton>
      <UiButton
        v-else
        @click="close(); $emit('services')"
      >
        View Services
      </UiButton>
    </template>
  </MessagingList>
</template>
