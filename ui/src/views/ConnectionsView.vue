<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, proxyRefs, ref } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import SubNav from '@/components/SubNav.vue'
import { UiButton, UiIconButton, UiCallout, UiConfirmDialog, UiLoadingState, UiPageShell } from '@/components/ui'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import { useAccountCredentials } from './accounts/useAccountCredentials'
import AccountInventory from './accounts/AccountInventory.vue'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import BotsPanel from './connections/BotsPanel.vue'
import ChannelsPanel from './connections/ChannelsPanel.vue'
import ConnectionDiagnosticsPanel from './connections/ConnectionDiagnosticsPanel.vue'
import ConnectivityPanel from './connections/ConnectivityPanel.vue'
import ConnectivitySetupPanel from './connections/ConnectivitySetupPanel.vue'
import DestinationsPanel from './connections/DestinationsPanel.vue'
import HandoffRulesPanel from './connections/HandoffRulesPanel.vue'
import SlackBotSidePanel from './connections/SlackBotSidePanel.vue'
import { useCommunicationTopology } from './connections/useCommunicationTopology'
import { useConnectionCredentials } from './connections/useConnectionCredentials'
import { useIngressEndpointEditor } from './connections/useIngressEndpointEditor'
import { useSlackProfileEditor } from './connections/useSlackProfileEditor'
import type {
  CommunicationProfile,
  ConnectionSection,
  OAuthReturnStatus,
} from './connections/types'

const SECTION_KEYS: ConnectionSection[] = [
  'services',
  'bots',
  'channels',
  'destinations',
  'handoff-rules',
  'connectivity',
  'diagnostics',
]
const OAUTH_RETURN_STATUSES = new Set<OAuthReturnStatus>([
  'connected',
  'denied',
  'expired',
  'repair-required',
  'error',
])

const route = useRoute()
const router = useRouter()

const { projectId, changesProjectScope } = useProjectRouteScope(route)
const accountAttachProjectId = computed<number | null>(() => projectId.value)
const controller = useConnectionCredentials(projectId)
const connections = proxyRefs(controller)
const { authStatus, loading, busyAction, serviceGroups, connectedConnections, openAddConnection, load: loadCredentials } = controller
const editor = useAccountCredentials(accountAttachProjectId)
const issues = computed(() => [
  { title: 'Could not load available Accounts', text: connections.accountsError, at: connections.accountsReadAt },
  { title: 'Could not refresh project connections', text: (authStatus.value || activeSection.value !== 'services') && connections.authError, at: connections.authReadAt },
].filter(issue => issue.text))
const activeSection = ref<ConnectionSection>('services')
const {
  profiles: communicationProfiles,
  targets: communicationTargets,
  surfaces: communicationSurfaces,
  routes: communicationRoutes,
  loading: communicationTopologyLoading,
  states: topologyReads,
  load: loadCommunicationTopology,
} = useCommunicationTopology(projectId)
const {
  status: ingressStatus,
  loading: ingressLoading,
  panelOpen: ingressSetupOpen,
  message: ingressMessage,
  form: ingressForm,
  load: loadIngressStatus,
  openPanel: openIngressPanel,
  save: saveIngressSetup,
  sync: syncIngress,
} = useIngressEndpointEditor({
  projectId,
  busyAction,
  onTopologyChanged: loadCommunicationTopology,
})
const communicationSetupLoading = computed(
  () => communicationTopologyLoading.value || ingressLoading.value,
)
const slackReady = computed(() => connections.ready && topologyReads.value.profiles.loaded)
const {
  panelOpen: slackProfilePanelOpen,
  message: slackProfileMessage,
  isNew: isNewSlackProfile,
  form: slackProfileForm,
  connections: slackConnections,
  connectionOptions: slackConnectionOptions,
  teamLabel: slackProfileTeamLabel,
  openAdd: openAddSlackProfile,
  edit: editSlackProfile,
  close: closeSlackProfile,
  save: saveSlackProfile,
} = useSlackProfileEditor({
  projectId,
  ready: slackReady,
  profiles: communicationProfiles,
  connectedConnections,
  busyAction,
  reload: loadCommunicationSetup,
})

const subNavGroups = computed(() => [
  {
    label: 'Service setup',
    items: [
      { key: 'services', label: 'Services', icon: 'plug', reserveCount: true, count: authStatus.value ? serviceGroups.value.length : undefined },
    ],
  },
  {
    label: 'Messaging setup',
    items: [
      { key: 'bots', label: 'Bots', icon: 'chat', reserveCount: true, count: topologyReads.value.profiles.loaded ? communicationProfiles.value.length : undefined },
      {
        key: 'channels',
        label: 'Channels',
        icon: 'megaphone',
        reserveCount: true, count: topologyReads.value.surfaces.loaded ? communicationSurfaces.value.length : undefined,
      },
      {
        key: 'destinations',
        label: 'Destinations',
        icon: 'arrow-right',
        reserveCount: true, count: topologyReads.value.targets.loaded ? communicationTargets.value.length : undefined,
      },
      {
        key: 'handoff-rules',
        label: 'Handoff rules',
        icon: 'git-branch',
        reserveCount: true, count: topologyReads.value.routes.loaded ? communicationRoutes.value.length : undefined,
      },
    ],
  },
  {
    label: 'Inbound',
    items: [
      {
        key: 'connectivity',
        label: 'Connectivity',
        icon: 'globe',
        reserveCount: true, count: ingressStatus.value?.routes?.length,
      },
    ],
  },
  {
    label: 'Advanced',
    items: [{ key: 'diagnostics', label: 'Technical diagnostics', icon: 'lifebuoy' }],
  },
])

function isConnectionSection(value: unknown): value is ConnectionSection {
  return typeof value === 'string' && SECTION_KEYS.includes(value as ConnectionSection)
}

function setActiveSection(value: string): void {
  if (!isConnectionSection(value) || value === activeSection.value) return
  activeSection.value = value
  void router.replace({ query: { ...route.query, section: value } })
}

function applySectionFromQuery(value: unknown): void {
  if (isConnectionSection(value)) activeSection.value = value
}

let retired = false
onBeforeUnmount(() => { retired = true })
async function load(): Promise<void> {
  if (retired || !projectId.value || Number.isNaN(projectId.value)) return
  const requestedProjectId = projectId.value
  applySectionFromQuery(route.query.section)
  await loadCredentials(loadCommunicationSetup)
  if (retired || requestedProjectId !== projectId.value || editor.panelOpen || connections.attachPanelOpen) return
  if (!handleOAuthReturnQuery(route.query.oauth_status, route.query.provider_key) && typeof route.query.provider_key === 'string')
    openAddConnection(route.query.provider_key, typeof route.query.attach === 'string' ? route.query.attach : undefined)
}

async function refresh(event: MouseEvent) {
  const button = event.currentTarget
  const restoreFocus = button instanceof HTMLButtonElement && document.activeElement === button
  const path = route.fullPath
  const section = activeSection.value
  await load()
  await nextTick()
  if (!restoreFocus || retired || route.fullPath !== path || activeSection.value !== section || document.activeElement !== document.body) return
  // A successful retry removes its callout. The selected tab stays next to it.
  if (!button.isConnected) document.getElementById('cs-subnav-' + section)?.focus()
  else if (!button.disabled) button.focus({ preventScroll: true })
}

async function loadCommunicationSetup(): Promise<void> {
  await Promise.all([loadCommunicationTopology(), loadIngressStatus()])
}

/** Slack is the remaining profile-managed HTTP ingress editor. */
function editBot(profile: CommunicationProfile): void {
  if (profile.provider_facets?.['slack-bot']) {
    draftChanged = false
    editSlackProfile(profile)
  }
}

function openAddBot(provider: string): void {
  draftChanged = false
  if (provider === 'slack-bot') openAddSlackProfile()
}

let draftChanged = false
const discard = ref<'bot' | 'endpoint' | null>(null)
function openIngressSetup() {
  draftChanged = false
  openIngressPanel()
}
function closeForm() {
  discard.value = null
  draftChanged = false
  if (slackProfilePanelOpen.value) closeSlackProfile()
  ingressSetupOpen.value = false
}
function retireAccountForm() {
  // A new visit also replaces the panel. Only discard when access is lost.
  if (retired || connections.ready) return
  editor.closeAccount()
  connections.closeAttachPanel()
  connections.pendingDetach = null
}
function retireBotForm() {
  if (retired || slackReady.value) return
  if (discard.value === 'bot') discard.value = null
  closeSlackProfile()
}
async function saveSettings(id: string, save: () => Promise<void>) {
  if (busyAction.value) return
  const button = document.querySelector<HTMLButtonElement>(`button[form="${id}"]`)
  await save()
  await nextTick()
  // The disabled submit button can lose focus while the request is pending.
  if (!retired && button?.isConnected && !button.disabled) button.focus({ preventScroll: true })
}
function requestClose() {
  if (busyAction.value) return
  if (draftChanged) discard.value = slackProfilePanelOpen.value ? 'bot' : 'endpoint'
  else closeForm()
}

function clearProviderQuery(): void {
  if (!route.query.provider_key || retired) return
  const nextQuery = { ...route.query }
  delete nextQuery.provider_key
  delete nextQuery.attach
  void router.replace({ query: nextQuery })
}

function oauthReturnStatus(value: unknown): OAuthReturnStatus | null {
  if (value === 'stale-attempt') return 'expired'
  return typeof value === 'string' && OAUTH_RETURN_STATUSES.has(value as OAuthReturnStatus)
    ? (value as OAuthReturnStatus)
    : null
}

function handleOAuthReturnQuery(statusValue: unknown, providerValue: unknown): boolean {
  const status = oauthReturnStatus(statusValue)
  if (!status) return false
  editor.applyOAuthReturn(status, typeof providerValue === 'string' ? providerValue : null)
  clearOAuthReturnQuery()
  return true
}

function clearOAuthReturnQuery(): void {
  const nextQuery = { ...router.currentRoute.value.query }
  delete nextQuery.oauth_status
  delete nextQuery.provider_key
  delete nextQuery.attach
  void router.replace({ query: nextQuery })
}

async function refreshOAuthReturn(statusValue: unknown, providerValue: unknown): Promise<void> {
  await loadCredentials()
  if (!retired) handleOAuthReturnQuery(statusValue, providerValue)
}

useProjectScopedLoader({
  projectId,
  load,
})
onBeforeRouteUpdate((to) => {
  if (changesProjectScope(to)) return
  applySectionFromQuery(to.query.section)
  if (oauthReturnStatus(to.query.oauth_status)) {
    void refreshOAuthReturn(to.query.oauth_status, to.query.provider_key)
    return
  }
  if (!connections.attachPanelOpen && !editor.panelOpen && typeof to.query.provider_key === 'string')
    openAddConnection(to.query.provider_key, typeof to.query.attach === 'string' ? to.query.attach : undefined)
})
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      :project-id="projectId"
      title="Connections"
      description="Choose which services and messaging accounts this project can use."
      :breadcrumbs="[{ label: 'Connections' }]"
    >
      <template #actions>
        <UiIconButton
          icon-left="refresh"
          aria-label="Refresh connections"
          title="Refresh connections"
          :loading="loading || communicationSetupLoading"
          :disabled="!!busyAction || !!editor.busyAction"
          @click="refresh"
        >
          <span class="sr-only">Refresh</span>
        </UiIconButton>
        <UiButton
          variant="primary"
          icon-left="plus"
          :disabled="!connections.ready || !!busyAction"
          @click="openAddConnection()"
        >
          Add connection
        </UiButton>
      </template>
    </ProjectPageHeader>

    <SubNav
      inline
      :groups="subNavGroups"
      :active-key="activeSection"
      aria-label="Connection sections"
      @change="setActiveSection"
    />
    <UiCallout
      v-for="issue in issues"
      :key="issue.title"
      :title="issue.title"
      :tone="issue.at ? 'warning' : 'danger'"
    >
      <span v-if="issue.at"> Showing data from <time :datetime="issue.at">{{ formatAbsoluteDateTime(issue.at) }}</time>.</span>
      <details>
        <summary class="focus-ring min-h-6 w-fit cursor-pointer">
          Technical details
        </summary>{{ issue.text }}
      </details>
      <template #actions>
        <UiButton
          size="sm"
          :loading="loading"
          @click="refresh"
        >
          Retry
        </UiButton>
      </template>
    </UiCallout>
    <UiCallout
      v-if="editor.oauthReturnMessage"
      :tone="editor.oauthReturnMessage.tone"
    >
      {{ editor.oauthReturnMessage.text }}
    </UiCallout>

    <div class="connection-sections">
      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-services"
        :hidden="activeSection !== 'services'"
      >
        <AccountInventory
          :editor="editor"
          :connections="connections"
          @add="openAddConnection"
          @retry="load"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-bots"
        :hidden="activeSection !== 'bots'"
      >
        <BotsPanel
          :bots="communicationProfiles"
          :slack-connections="slackConnections"
          :loading="connections.initializing || topologyReads.profiles.loading"
          :loaded="topologyReads.profiles.loaded"
          :credentials-loaded="connections.ready"
          :message="topologyReads.profiles.message ?? (slackProfileMessage?.tone === 'success' ? slackProfileMessage : null)"
          @refresh="loadCommunicationTopology('profiles')"
          @services="setActiveSection('services')"
          @add-connection="openAddConnection"
          @add-bot="openAddBot"
          @edit-bot="editBot"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-channels"
        :hidden="activeSection !== 'channels'"
      >
        <ChannelsPanel
          :channels="communicationSurfaces"
          :loading="connections.initializing || topologyReads.surfaces.loading"
          :loaded="topologyReads.surfaces.loaded"
          :message="topologyReads.surfaces.message"
          @refresh="loadCommunicationTopology('surfaces')"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-destinations"
        :hidden="activeSection !== 'destinations'"
      >
        <DestinationsPanel
          :destinations="communicationTargets"
          :loading="connections.initializing || topologyReads.targets.loading"
          :loaded="topologyReads.targets.loaded"
          :message="topologyReads.targets.message"
          @refresh="loadCommunicationTopology('targets')"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-handoff-rules"
        :hidden="activeSection !== 'handoff-rules'"
      >
        <HandoffRulesPanel
          :routes="communicationRoutes"
          :loading="connections.initializing || topologyReads.routes.loading"
          :loaded="topologyReads.routes.loaded"
          :message="topologyReads.routes.message"
          @refresh="loadCommunicationTopology('routes')"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-connectivity"
        :hidden="activeSection !== 'connectivity'"
      >
        <ConnectivityPanel
          :ingress-status="ingressStatus ?? null"
          :loading="connections.initializing || ingressLoading"
          :syncing="busyAction === 'ingress:sync'"
          :message="ingressMessage"
          @refresh="loadIngressStatus"
          @configure="openIngressSetup"
          @bots="setActiveSection('bots')"
          @sync="syncIngress"
          @confirm-manual="syncIngress"
        />
      </div>

      <div
        role="tabpanel"
        aria-labelledby="cs-subnav-diagnostics"
        :hidden="activeSection !== 'diagnostics'"
      >
        <UiLoadingState
          v-if="!authStatus && loading"
          label="Loading diagnostics"
          shape="detail"
        />
        <ConnectionDiagnosticsPanel
          v-else-if="authStatus"
          :auth-status="authStatus"
        />
      </div>
    </div>

    <AddAccountPanel
      v-if="connections.ready"
      :key="connections.attachVisit + '-' + editor.drawerVisit"
      :editor="editor"
      :connections="connections"
      @vue:before-unmount="retireAccountForm"
      @close="clearProviderQuery"
    />
    <SlackBotSidePanel
      v-if="slackReady"
      :model-value="slackProfilePanelOpen"
      :form="slackProfileForm"
      :is-new="isNewSlackProfile"
      :slack-connection-options="slackConnectionOptions"
      :team-label="slackProfileTeamLabel"
      :message="slackProfileMessage"
      :busy-action="busyAction"
      @vue:before-unmount="retireBotForm"
      @update:model-value="requestClose"
      @update:form="slackProfileForm = $event; draftChanged = true"
      @save="saveSettings('slack-settings', saveSlackProfile)"
    />

    <ConnectivitySetupPanel
      :model-value="ingressSetupOpen"
      :form="ingressForm"
      :busy-action="busyAction"
      :message="ingressMessage"
      @update:model-value="requestClose"
      @update:form="ingressForm = $event; draftChanged = true"
      @save="saveSettings('endpoint-settings', saveIngressSetup)"
    />
    <UiConfirmDialog
      :model-value="!!discard"
      :title="discard === 'bot' ? 'Discard bot changes?' : 'Discard endpoint changes?'"
      description="Your unsaved edits will be lost."
      cancel-label="Keep editing"
      confirm-label="Discard changes"
      tone="danger"
      @update:model-value="discard = null"
      @confirm="closeForm"
    />
  </UiPageShell>
</template>

<style scoped>
.connection-sections > :not([aria-labelledby="cs-subnav-services"]) {
  padding: var(--inset);
  background: var(--panel);
  border-radius: var(--radius);
}
</style>
