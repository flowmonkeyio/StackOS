<script setup lang="ts">
import { computed, onBeforeUnmount, onBeforeUpdate, ref } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { projectIdFromRoute } from '@/lib/stackos/projectNavigation'

import ComputerConnection from '@/components/domain/ComputerConnection.vue'
import ProjectPageHeader from '@/components/domain/ProjectPageHeader.vue'
import SubNav from '@/components/SubNav.vue'
import { UiButton, UiCallout, UiConfirmDialog, UiPageShell } from '@/components/ui'
import { useConnectedComputers } from '@/composables/useConnectedComputers'
import { useProjectRouteScope } from '@/composables/useProjectRouteScope'
import { useProjectScopedLoader } from '@/composables/useProjectScopedLoader'
import { useAuthStore } from '@/stores/auth'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import { useAccountCredentials } from './accounts/useAccountCredentials'
import AttachAccountPanel from './connections/AttachAccountPanel.vue'
import ConnectedServicesPanel from './connections/ConnectedServicesPanel.vue'
import ConnectionMessagingPanels from './connections/ConnectionMessagingPanels.vue'
import ConnectionStateSummaryCard from './connections/ConnectionStateSummaryCard.vue'
import ConnectivitySetupPanel from './connections/ConnectivitySetupPanel.vue'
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
  'services', 'computers', 'bots', 'channels',
  'destinations', 'handoff-rules', 'connectivity', 'diagnostics',
]
const SERVER_SECTION_KEYS: ConnectionSection[] = ['services', 'computers']
const OAUTH_RETURN_STATUSES = new Set<OAuthReturnStatus>([
  'connected', 'denied', 'expired', 'repair-required', 'error',
])

const auth = useAuthStore()
const isServerMode = computed(() => auth.mode === 'server')
const route = useRoute()
const router = useRouter()

const { projectId, changesProjectScope } = useProjectRouteScope(route)
const accountAttachProjectId = computed<number | null>(() => projectId.value)
const computersState = useConnectedComputers({
  projectId,
  enabled: () => isServerMode.value,
  fallbackError: 'Computer status unavailable.',
})
const authorizedComputerCount = computed(
  () => computersState.computers.value.filter((item) => item.status === 'authorized').length,
)
const initialLoadComplete = ref(false)
const credentials = useConnectionCredentials(projectId)
const accounts = useAccountCredentials(accountAttachProjectId)
const activeSection = ref<ConnectionSection>('services')
const topology = useCommunicationTopology(projectId)
const ingress = useIngressEndpointEditor({
  projectId,
  busyAction: credentials.busyAction,
  onTopologyChanged: topology.load,
})
const communicationSetupLoading = computed(
  () => topology.loading.value || ingress.loading.value,
)
const slackProfile = useSlackProfileEditor({
  projectId,
  profiles: topology.profiles,
  connectedConnections: credentials.connectedConnections,
  busyAction: credentials.busyAction,
  reload: loadCommunicationSetup,
})

const subNavGroups = computed(() => {
  const servicesItem = {
    key: 'services',
    label: 'Services',
    icon: 'plug',
    count: credentials.authStatus.value ? credentials.activeConnections.value.length : undefined,
  }
  if (isServerMode.value) {
    return [
      {
        label: 'Connections',
        items: [
          servicesItem,
          {
            key: 'computers',
            label: 'Computers',
            icon: 'chip',
            count: computersState.loaded.value ? authorizedComputerCount.value : undefined,
          },
        ],
      },
    ]
  }
  return [
    { label: 'Service setup', items: [servicesItem] },
    {
      label: 'Messaging setup',
      items: [
        {
          key: 'bots',
          label: 'Bots',
          icon: 'chat',
          count: topology.states.value.profiles.loaded ? topology.profiles.value.length : undefined,
        },
        {
          key: 'channels',
          label: 'Channels',
          icon: 'megaphone',
          count: topology.states.value.surfaces.loaded ? topology.surfaces.value.length : undefined,
        },
        {
          key: 'destinations',
          label: 'Destinations',
          icon: 'arrow-right',
          count: topology.states.value.targets.loaded ? topology.targets.value.length : undefined,
        },
        {
          key: 'handoff-rules',
          label: 'Handoff rules',
          icon: 'git-branch',
          count: topology.states.value.routes.loaded ? topology.routes.value.length : undefined,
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
          count: ingress.status.value?.routes?.length,
        },
      ],
    },
    {
      label: 'Advanced',
      items: [{ key: 'diagnostics', label: 'Technical diagnostics', icon: 'lifebuoy' }],
    },
  ]
})

function isConnectionSection(value: unknown): value is ConnectionSection {
  if (typeof value !== 'string') return false
  const allowed = isServerMode.value
    ? SERVER_SECTION_KEYS
    : SECTION_KEYS.filter((key) => key !== 'computers')
  return allowed.includes(value as ConnectionSection)
}

function setActiveSection(value: string): void {
  if (!isConnectionSection(value) || value === activeSection.value) return
  activeSection.value = value
  void router.replace({ query: { ...route.query, section: value } })
}

function applySectionFromQuery(value: unknown): void {
  if (isConnectionSection(value)) activeSection.value = value
  else if (!isConnectionSection(activeSection.value)) activeSection.value = 'services'
}

let activeProjectId = projectId.value
let loadGeneration = 0
let retired = false
function releaseProjectScope(nextProjectId: number): void {
  loadGeneration += 1
  initialLoadComplete.value = false
  accounts.panelOpen.value = false
  accounts.resetNativeAccountDraft()
  slackProfile.panelOpen.value = false
  credentials.syncProjectScope(nextProjectId)
  computersState.reset()
  topology.reset()
  ingress.reset()
}
async function load(targetProjectId?: number): Promise<void> {
  const requestedProjectId = typeof targetProjectId === 'number' ? targetProjectId : projectId.value
  if (retired || !requestedProjectId || Number.isNaN(requestedProjectId)) return
  if (requestedProjectId !== activeProjectId) {
    releaseProjectScope(requestedProjectId)
    activeProjectId = requestedProjectId
  }
  const generation = ++loadGeneration
  try {
    applySectionFromQuery(route.query.section)
    await Promise.all([
      credentials.load(requestedProjectId),
      isServerMode.value ? computersState.refresh() : loadCommunicationSetup(),
    ])
    if (retired || generation !== loadGeneration || requestedProjectId !== activeProjectId) return
    if (!handleOAuthReturnQuery(route.query.oauth_status, route.query.provider_key)) {
      const providerKey =
        typeof route.query.provider_key === 'string' ? route.query.provider_key : undefined
      if (providerKey) credentials.openAddConnection(providerKey)
    }
  } finally {
    if (!retired && generation === loadGeneration && requestedProjectId === activeProjectId) {
      initialLoadComplete.value = true
    }
  }
}

async function loadCommunicationSetup(): Promise<void> {
  if (isServerMode.value) return
  await Promise.all([topology.load(), ingress.load()])
}

/** Slack is the remaining profile-managed HTTP ingress editor. */
function editBot(profile: CommunicationProfile): void {
  if (profile.provider_facets?.['slack-bot']) {
    slackProfile.edit(profile)
  }
}

function openAddBot(provider: string): void {
  if (provider === 'slack-bot') slackProfile.openAdd()
}

function clearProviderQuery(): void {
  if (!route.query.provider_key) return
  const nextQuery = { ...route.query }
  delete nextQuery.provider_key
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
  accounts.applyOAuthReturn(status, typeof providerValue === 'string' ? providerValue : null)
  clearOAuthReturnQuery()
  return true
}

function clearOAuthReturnQuery(): void {
  const nextQuery = { ...router.currentRoute.value.query }
  delete nextQuery.oauth_status
  delete nextQuery.provider_key
  void router.replace({ query: nextQuery })
}

function setAccountPanelOpen(open: boolean): void {
  accounts.panelOpen.value = open
  if (!open) {
    accounts.resetNativeAccountDraft()
    clearProviderQuery()
  }
}

function openCreateAccount(): void {
  accounts.openAddAccount(credentials.providerFilter.value || undefined)
}

async function saveProjectAccount(
  ...args: Parameters<typeof accounts.saveAccount>
): Promise<void> {
  const credentialRef = await accounts.saveAccount(...args)
  if (credentialRef) await refreshSavedProjectAccount(credentialRef)
  if (!accounts.panelOpen.value) clearProviderQuery()
}

async function saveProjectAccountAndContinue(
  ...args: Parameters<typeof accounts.saveAndContinueNativeAuthorization>
): Promise<void> {
  const credentialRef = await accounts.saveAndContinueNativeAuthorization(...args)
  if (credentialRef) await refreshSavedProjectAccount(credentialRef)
  if (!accounts.panelOpen.value) clearProviderQuery()
}

async function refreshSavedProjectAccount(credentialRef: string): Promise<void> {
  const accountMessage = accounts.accountMessages.value[credentialRef]
  if (accountMessage) {
    credentials.connectionMessages.value = {
      ...credentials.connectionMessages.value,
      [credentialRef]: accountMessage,
    }
  }
  credentials.closeAttachPanel()
  await credentials.load()
}

async function startProvider(
  ...args: Parameters<typeof accounts.startProvider>
): Promise<void> {
  const authorizationUrl = await accounts.startProvider(...args)
  if (authorizationUrl) {
    window.open(authorizationUrl, '_self', 'noopener,noreferrer')
  }
}

async function refreshOAuthReturn(statusValue: unknown, providerValue: unknown): Promise<void> {
  await credentials.load()
  handleOAuthReturnQuery(statusValue, providerValue)
}

useProjectScopedLoader({
  projectId,
  load: ({ projectId: id }) => load(id),
})
onBeforeRouteUpdate((to) => {
  if (changesProjectScope(to)) {
    const nextProjectId = projectIdFromRoute(to)
    if (nextProjectId !== null && nextProjectId !== activeProjectId) {
      releaseProjectScope(nextProjectId)
      applySectionFromQuery(to.query.section)
    }
    return
  }
  applySectionFromQuery(to.query.section)
  if (oauthReturnStatus(to.query.oauth_status)) {
    void refreshOAuthReturn(to.query.oauth_status, to.query.provider_key)
    return
  }
  if (typeof to.query.provider_key === 'string') {
    credentials.openAddConnection(to.query.provider_key)
  }
})
const removeAfterEach = router.afterEach((_to, _from, failure) => {
  if (failure || retired) return
  if (Number.isSafeInteger(projectId.value) && projectId.value !== activeProjectId) {
    void load(projectId.value)
  }
})
onBeforeUpdate(() => {
  if (!retired && Number.isSafeInteger(projectId.value) && projectId.value !== activeProjectId) {
    void load(projectId.value)
  }
})
onBeforeUnmount(() => {
  retired = true
  removeAfterEach()
})
</script>

<template>
  <UiPageShell>
    <ProjectPageHeader
      :project-id="projectId"
      title="Connections"
      :description="
        isServerMode
          ? 'Choose which reusable Accounts and connected computers this project can use. Credentials stay stored on the StackOS server.'
          : 'Choose which reusable Accounts this project can use. Messaging profiles reference explicit Account bindings, while Telegram bot and user sessions run through TDLib.'
      "
      :breadcrumbs="[{ label: 'Connections' }]"
    >
      <template #actions>
        <UiButton
          variant="secondary"
          size="sm"
          icon-left="refresh"
          :loading="credentials.loading.value || (isServerMode ? computersState.loading.value : communicationSetupLoading)"
          @click="load()"
        >
          Refresh
        </UiButton>
        <UiButton
          variant="primary"
          size="sm"
          icon-left="plus"
          @click="credentials.openAddConnection()"
        >
          Add connection
        </UiButton>
      </template>
    </ProjectPageHeader>

    <UiCallout
      v-if="credentials.error.value"
      tone="danger"
    >
      {{ credentials.error.value }}
    </UiCallout>

    <UiCallout
      v-if="accounts.oauthReturnMessage.value"
      :tone="accounts.oauthReturnMessage.value.tone"
    >
      {{ accounts.oauthReturnMessage.value.text }}
    </UiCallout>

    <ConnectionStateSummaryCard
      :initial-load-complete="initialLoadComplete"
      :auth-loaded="credentials.authStatus.value !== null"
      :is-server-mode="isServerMode"
      :attention-count="credentials.attentionConnections.value.length"
      :connected-service-count="credentials.connectedServiceCount.value"
      :computers-loaded="computersState.loaded.value"
      :computers-error="computersState.error.value"
      :authorized-computer-count="authorizedComputerCount"
      :profiles-loaded="topology.states.value.profiles.loaded"
      :profiles-loading="topology.states.value.profiles.loading"
      :profiles-count="topology.profiles.value.length"
      :surfaces-loaded="topology.states.value.surfaces.loaded"
      :surfaces-loading="topology.states.value.surfaces.loading"
      :surfaces-count="topology.surfaces.value.length"
      :ingress-status="ingress.status.value"
      :ingress-loading="ingress.loading.value"
      @select-section="setActiveSection"
    />

    <div class="flex flex-col gap-5 lg:flex-row lg:items-start">
      <SubNav
        class="lg:sticky lg:top-4 lg:w-52 lg:shrink-0"
        :groups="subNavGroups"
        :active-key="activeSection"
        aria-label="Connection sections"
        @change="setActiveSection"
      />

      <div class="min-w-0 flex-1">
        <div
          role="tabpanel"
          aria-labelledby="cs-subnav-services"
          :hidden="activeSection !== 'services'"
        >
          <ConnectedServicesPanel
            :loading="credentials.loading.value"
            :loaded="credentials.authStatus.value !== null"
            :error="credentials.error.value"
            :service-groups="credentials.serviceGroups.value"
            :connections-count="credentials.activeConnections.value.length"
            :connection-messages="credentials.connectionMessages.value"
            :busy-action="credentials.busyAction.value"
            @add-connection="credentials.openAddConnection"
            @manage-account="accounts.openEditAccount"
            @detach-connection="credentials.requestDetach"
            @refresh="credentials.load()"
          />
        </div>

        <div
          v-if="isServerMode"
          role="tabpanel"
          aria-labelledby="cs-subnav-computers"
          :hidden="activeSection !== 'computers'"
        >
          <ComputerConnection
            :project-id="projectId"
            :state="computersState"
          />
        </div>

        <ConnectionMessagingPanels
          v-if="!isServerMode"
          :active-section="activeSection"
          :auth-status="credentials.authStatus.value"
          :profiles="topology.profiles.value"
          :surfaces="topology.surfaces.value"
          :targets="topology.targets.value"
          :routes="topology.routes.value"
          :slack-connections="slackProfile.connections.value"
          :slack-profile-message="slackProfile.message.value"
          :topology-reads="topology.states.value"
          :ingress-status="ingress.status.value"
          :ingress-loading="ingress.loading.value"
          :ingress-syncing="credentials.busyAction.value === 'ingress:sync'"
          :ingress-message="ingress.message.value"
          @add-connection="credentials.openAddConnection"
          @add-bot="openAddBot"
          @edit-bot="editBot"
          @refresh-topology="topology.load"
          @refresh-ingress="ingress.load"
          @configure-ingress="ingress.openPanel"
          @sync-ingress="ingress.sync()"
          @confirm-manual-ingress="ingress.sync"
        />
      </div>
    </div>

    <AttachAccountPanel
      :model-value="credentials.attachPanelOpen.value"
      :selected-account-ref="credentials.selectedAccountRef.value"
      :account-options="credentials.accountOptions.value"
      :message="
        credentials.selectedAccountRef.value
          ? (credentials.connectionMessages.value[credentials.selectedAccountRef.value] ?? null)
          : null
      "
      :busy="
        Boolean(
          credentials.selectedAccountRef.value &&
            credentials.busyAction.value === `${credentials.selectedAccountRef.value}:attach`,
        )
      "
      @update:model-value="
        (open) => (open ? (credentials.attachPanelOpen.value = true) : credentials.closeAttachPanel())
      "
      @update:selected-account-ref="credentials.selectAccount(String($event ?? ''))"
      @attach="credentials.attachSelectedAccount"
      @create-account="openCreateAccount"
    />

    <AddAccountPanel
      :model-value="accounts.panelOpen.value"
      :selected-provider="accounts.selectedProvider.value"
      :visible-auth-providers="accounts.visibleAuthProviders.value"
      :provider-options="accounts.providerOptions.value"
      :provider-messages="accounts.providerMessages.value"
      :field-errors="accounts.fieldErrors.value"
      :busy-action="accounts.busyAction.value"
      :editing="accounts.editing.value"
      :secret-present="accounts.editingSecretPresent.value"
      :native-authorization-active="accounts.nativeAuthorizationActive.value"
      :native-authorization-state="accounts.nativeAuthorization.value"
      :native-authorization-mode="accounts.nativeAuthorizationMode.value"
      :native-authorization-allows-qr="accounts.nativeAuthorizationAllowsQr.value"
      :native-authorization-busy="accounts.nativeAuthorizationBusy.value"
      :native-session-active="accounts.nativeSessionActive.value"
      :native-session-state="accounts.nativeSession.value"
      :native-session-busy="accounts.nativeSessionBusy.value"
      :native-account-draft-dirty="accounts.nativeAccountDraftDirty.value"
      :telegram-application-configured="accounts.telegramApplicationConfigured.value"
      :telegram-application-busy="accounts.telegramApplicationBusy.value"
      :telegram-application-error="accounts.telegramApplicationError.value"
      :auth-methods="accounts.authMethods"
      :selected-method-key="accounts.selectedMethodKey"
      :selected-method="accounts.selectedMethod"
      :supports-credential="accounts.supportsCredential"
      :input-type="accounts.inputType"
      :is-secret-field="accounts.isSecretField"
      :method-fields="accounts.methodFields"
      :has-field-options="accounts.hasFieldOptions"
      :field-options="accounts.fieldOptions"
      :display-name-value="accounts.displayNameValue"
      :set-display-name-value="accounts.setDisplayNameValue"
      :field-value="accounts.fieldValue"
      :set-field-value="accounts.setFieldValue"
      @update:model-value="setAccountPanelOpen"
      @select-provider="accounts.setSelectedProvider"
      @select-method="accounts.setSelectedMethod"
      @start-provider="startProvider"
      @save-account="saveProjectAccount"
      @save-and-continue="saveProjectAccountAndContinue"
      @update:native-authorization-mode="accounts.setNativeAuthorizationMode"
      @start-native-authorization="accounts.restartNativeAuthorization"
      @submit-native-authorization="accounts.submitNativeAuthorization"
      @cancel-native-authorization="accounts.cancelNativeAuthorization"
      @refresh-native-authorization="accounts.refreshNativeAuthorization"
      @connect-native-session="accounts.connectNativeSession"
      @disconnect-native-session="accounts.disconnectNativeSession"
      @refresh-native-session="accounts.refreshNativeSession"
      @refresh-telegram-application="accounts.refreshTelegramApplicationStatus"
      @go-plugins="router.push(`/projects/${projectId}/plugins`)"
    />

    <SlackBotSidePanel
      v-if="!isServerMode"
      v-model="slackProfile.panelOpen.value"
      v-model:form="slackProfile.form.value"
      :is-new="slackProfile.isNew.value"
      :slack-connection-options="slackProfile.connectionOptions.value"
      :team-label="slackProfile.teamLabel.value"
      :message="slackProfile.message.value"
      :busy-action="credentials.busyAction.value"
      @save="slackProfile.save"
    />

    <ConnectivitySetupPanel
      v-if="!isServerMode"
      v-model="ingress.panelOpen.value"
      v-model:form="ingress.form.value"
      :busy-action="credentials.busyAction.value"
      :message="ingress.message.value"
      @save="ingress.save"
    />

    <UiConfirmDialog
      :model-value="Boolean(credentials.pendingDetach.value)"
      title="Detach this Account?"
      :description="
        credentials.pendingDetach.value
          ? `${credentials.pendingDetach.value.display_name} will stop being available to this project. The Account remains available elsewhere.`
          : undefined
      "
      confirm-label="Detach Account"
      cancel-label="Keep attached"
      tone="danger"
      :loading="
        Boolean(
          credentials.pendingDetach.value &&
            credentials.busyAction.value === `${credentials.pendingDetach.value.credential_ref}:detach`,
        )
      "
      @update:model-value="
        (open) => {
          if (!open) credentials.pendingDetach.value = null
        }
      "
      @confirm="credentials.confirmDetach"
      @cancel="credentials.pendingDetach.value = null"
    />
  </UiPageShell>
</template>
