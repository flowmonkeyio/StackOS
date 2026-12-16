import { computed, onBeforeUnmount, ref, type ComputedRef, type Ref } from 'vue'

import { formatApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'

import {
  connectionTitle,
  parseCsv,
  slackIdentified,
  slackProfileCredentialRef,
} from './formatters'
import { buildSlackProfilePayload, slackProfileNeedsTestedConnection } from './profilePayloads'
import type {
  CommunicationProfile,
  ConnectionRow,
  MessageTone,
  SlackProfileForm,
} from './types'

interface SlackProfileEditorOptions {
  projectId: ComputedRef<number>
  ready: ComputedRef<boolean>
  profiles: Ref<CommunicationProfile[]>
  connectedConnections: ComputedRef<ConnectionRow[]>
  busyAction: Ref<string | null>
  reload: () => Promise<void>
}

export function useSlackProfileEditor(options: SlackProfileEditorOptions) {
  let retired = false
  onBeforeUnmount(() => { retired = true })
  let owner: number | null = null
  let profileRef: string | null = null
  const panelOpen = ref(false)
  const message = ref<{ tone: MessageTone; text: string } | null>(null)
  const isNew = ref(false)
  const form = ref<SlackProfileForm>(emptyForm())

  const connections = computed(() =>
    options.connectedConnections.value.filter(
      (connection) => connection.provider_key === 'slack-bot',
    ),
  )
  const connectionOptions = computed(() =>
    connections.value.map((connection) => ({
      value: connection.credential_ref,
      label: connectionTitle(connection),
    })),
  )
  const teamLabel = computed(() => {
    const connection = connections.value.find(
      (item) => item.credential_ref === form.value.credential_ref,
    )
    const meta = connection?.account?.metadata_json as Record<string, unknown> | undefined
    const team = meta?.team ?? meta?.team_id
    return typeof team === 'string' ? team : ''
  })

  function openAdd(): void {
    if (retired || !options.ready.value || options.busyAction.value) return
    owner = options.projectId.value
    profileRef = null
    form.value = {
      ...emptyForm(),
      key: 'slack-bot',
      credential_ref: connections.value[0]?.credential_ref ?? '',
      identity_display_name: 'Slack Bot',
      identity_voice: 'Clear, concise, and operational.',
    }
    isNew.value = true
    message.value = null
    panelOpen.value = true
  }

  function edit(profile: CommunicationProfile): void {
    if (retired || !options.ready.value || options.busyAction.value || profile.project_id !== options.projectId.value) return
    owner = options.projectId.value
    profileRef = profile.profile_ref
    const access = profile.access_policy
    const rawMentions = profile.trigger_policy['mention_patterns']
    form.value = {
      key: profile.key,
      credential_ref: slackProfileCredentialRef(profile),
      identity_display_name: String(profile.identity.display_name ?? profile.key),
      identity_purpose: String(profile.identity.purpose ?? ''),
      identity_voice: String(profile.identity.voice ?? ''),
      agent_default_instructions: String(profile.agent_guidance.default_instructions ?? ''),
      agent_boundaries: String(profile.agent_guidance.boundaries ?? ''),
      agent_escalation: String(profile.agent_guidance.escalation ?? ''),
      ingress_enabled: profile.provider_facets['slack-bot']?.ingress_enabled !== false,
      allowed_chat_refs: (access.allowed_surface_refs ?? []).join(', '),
      allowed_user_refs: (access.allowed_user_refs ?? []).join(', '),
      mention_patterns: (Array.isArray(rawMentions) ? (rawMentions as string[]) : []).join(', '),
    }
    isNew.value = false
    message.value = null
    panelOpen.value = true
  }

  function close(): void {
    panelOpen.value = false
    owner = null
    profileRef = null
    form.value = emptyForm()
    message.value = null
  }

  function current(): boolean {
    return !retired && panelOpen.value && options.ready.value && owner === options.projectId.value
  }

  async function save(): Promise<void> {
    if (!current() || options.busyAction.value) return
    const values = form.value
    const key = values.key.trim()
    const credentialRef = values.credential_ref.trim()
    const displayName = values.identity_display_name.trim()
    const allowedUserRefs = parseCsv(values.allowed_user_refs)
    const allowedSurfaceRefs = parseCsv(values.allowed_chat_refs)
    if (!key) return fail('Bot key is required.')
    if (!displayName) return fail('Bot display name is required.')
    if (!credentialRef) return fail('Choose a Slack connection.')
    if (allowedUserRefs.length === 0) {
      return fail('Allowlisted users are required before the bot can trigger agents.')
    }
    const existing = options.profiles.value.find((profile) => profile.key === key) ?? null
    if (isNew.value && existing) return fail('This bot key is in use. Choose another key.')
    if (!isNew.value && (!existing || existing.profile_ref !== profileRef))
      return fail('The selected bot has changed. Refresh Bots before editing.')
    const connection =
      connections.value.find((item) => item.credential_ref === credentialRef) ?? null
    if (slackProfileNeedsTestedConnection(existing, credentialRef) && !slackIdentified(connection)) {
      return fail(
        'Test the Slack connection first so StackOS can fetch the workspace identity from Slack.',
      )
    }
    options.busyAction.value = 'slack-profile:save'
    try {
      await callOperation(
        'communicationProfile.upsert',
        buildSlackProfilePayload({
          projectId: options.projectId.value,
          existing,
          selectedConnection: connection,
          key,
          credentialRef,
          displayName,
          identityPurpose: values.identity_purpose.trim(),
          identityVoice: values.identity_voice.trim(),
          agentDefaultInstructions: values.agent_default_instructions.trim(),
          agentBoundaries: values.agent_boundaries.trim(),
          agentEscalation: values.agent_escalation.trim(),
          allowedUserRefs,
          allowedSurfaceRefs,
          mentionPatterns: parseCsv(values.mention_patterns),
          ingressEnabled: values.ingress_enabled,
        }),
      )
      if (!current()) return
      message.value = { tone: 'success', text: `Saved ${key}.` }
      panelOpen.value = false
      await options.reload()
    } catch (err) {
      if (!current()) return
      message.value = {
        tone: 'danger',
        text: formatApiError(err, 'failed to save Slack bot'),
      }
    } finally {
      options.busyAction.value = null
    }
  }

  function fail(text: string): void {
    message.value = { tone: 'danger', text }
  }

  function emptyForm(): SlackProfileForm {
    return {
      key: '',
      credential_ref: '',
      identity_display_name: '',
      identity_purpose: '',
      identity_voice: '',
      agent_default_instructions: '',
      agent_boundaries: '',
      agent_escalation: '',
      ingress_enabled: true,
      allowed_chat_refs: '',
      allowed_user_refs: '',
      mention_patterns: '',
    }
  }

  return {
    panelOpen,
    message,
    isNew,
    form,
    connections,
    connectionOptions,
    teamLabel,
    openAdd,
    edit,
    close,
    save,
  }
}
