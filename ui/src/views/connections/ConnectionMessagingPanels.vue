<script setup lang="ts">
import BotsPanel from './BotsPanel.vue'
import ChannelsPanel from './ChannelsPanel.vue'
import ConnectionDiagnosticsPanel from './ConnectionDiagnosticsPanel.vue'
import ConnectivityPanel from './ConnectivityPanel.vue'
import DestinationsPanel from './DestinationsPanel.vue'
import HandoffRulesPanel from './HandoffRulesPanel.vue'
import type {
  CommunicationProfile,
  CommunicationRoute,
  CommunicationSurface,
  CommunicationTarget,
  ConnectionRow,
  ConnectionSection,
  IngressEndpointRoute,
  IngressEndpointStatusOut,
  MessageTone,
} from './types'

type TopologySource = 'profiles' | 'targets' | 'surfaces' | 'routes'

interface TopologyReadState {
  loading: boolean
  loaded: boolean
  message: { tone: MessageTone; text: string } | null
}

defineProps<{
  activeSection: ConnectionSection
  authStatus: unknown
  profiles: CommunicationProfile[]
  surfaces: CommunicationSurface[]
  targets: CommunicationTarget[]
  routes: CommunicationRoute[]
  slackConnections: ConnectionRow[]
  slackProfileMessage: { tone: MessageTone; text: string } | null
  topologyReads: Record<TopologySource, TopologyReadState>
  ingressStatus: IngressEndpointStatusOut | null
  ingressLoading: boolean
  ingressSyncing: boolean
  ingressMessage: { tone: MessageTone; text: string } | null
}>()

defineEmits<{
  (e: 'add-connection', providerKey: string): void
  (e: 'add-bot', provider: string): void
  (e: 'edit-bot', profile: CommunicationProfile): void
  (e: 'refresh-topology', source: TopologySource): void
  (e: 'refresh-ingress'): void
  (e: 'configure-ingress'): void
  (e: 'sync-ingress'): void
  (e: 'confirm-manual-ingress', route: IngressEndpointRoute): void
}>()
</script>

<template>
  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-bots"
    :hidden="activeSection !== 'bots'"
  >
    <BotsPanel
      :bots="profiles"
      :slack-connections="slackConnections"
      :loading="topologyReads.profiles.loading"
      :loaded="topologyReads.profiles.loaded"
      :credentials-loaded="authStatus !== null"
      :message="slackProfileMessage ?? topologyReads.profiles.message"
      @add-connection="$emit('add-connection', $event)"
      @add-bot="$emit('add-bot', $event)"
      @edit-bot="$emit('edit-bot', $event)"
    />
  </div>

  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-channels"
    :hidden="activeSection !== 'channels'"
  >
    <ChannelsPanel
      :channels="surfaces"
      :loading="topologyReads.surfaces.loading"
      :loaded="topologyReads.surfaces.loaded"
      :message="topologyReads.surfaces.message"
      @refresh="$emit('refresh-topology', 'surfaces')"
    />
  </div>

  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-destinations"
    :hidden="activeSection !== 'destinations'"
  >
    <DestinationsPanel
      :destinations="targets"
      :loading="topologyReads.targets.loading"
      :loaded="topologyReads.targets.loaded"
      :message="topologyReads.targets.message"
      @refresh="$emit('refresh-topology', 'targets')"
    />
  </div>

  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-handoff-rules"
    :hidden="activeSection !== 'handoff-rules'"
  >
    <HandoffRulesPanel
      :routes="routes"
      :loading="topologyReads.routes.loading"
      :loaded="topologyReads.routes.loaded"
      :message="topologyReads.routes.message"
      @refresh="$emit('refresh-topology', 'routes')"
    />
  </div>

  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-connectivity"
    :hidden="activeSection !== 'connectivity'"
  >
    <ConnectivityPanel
      :ingress-status="ingressStatus"
      :loading="ingressLoading"
      :syncing="ingressSyncing"
      :message="ingressMessage"
      @refresh="$emit('refresh-ingress')"
      @configure="$emit('configure-ingress')"
      @sync="$emit('sync-ingress')"
      @confirm-manual="$emit('confirm-manual-ingress', $event)"
    />
  </div>

  <div
    role="tabpanel"
    aria-labelledby="cs-subnav-diagnostics"
    :hidden="activeSection !== 'diagnostics'"
  >
    <ConnectionDiagnosticsPanel :auth-status="authStatus" />
  </div>
</template>
